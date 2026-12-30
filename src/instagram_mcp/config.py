"""User configuration contains no access tokens."""

import tempfile
import time
from pathlib import Path

import keyring
import platformdirs
from pydantic import BaseModel, Field

from instagram_mcp.graph import PROFILE, Error, Graph, Provider
from instagram_mcp.unified import handle, resolve

SERVICE = "bleschunov-instagram-mcp"


def location() -> Path:
    """Return the per-user configuration file."""
    return platformdirs.user_config_path("instagram-mcp") / "config.json"


class Settings(BaseModel):
    """Account names map to immutable Instagram IDs."""

    accounts: dict[str, str] = {}
    providers: dict[str, Provider] = {}
    refresh_after: dict[str, float] = {}
    default: str | None = None
    public_url: str | None = None
    port: int = Field(default=8765, ge=1, le=65535)

    @classmethod
    def load(cls) -> Settings:
        """Read the latest account selection."""
        path = location()
        return cls.model_validate_json(path.read_bytes()) if path.exists() else cls()

    def save(self) -> None:
        """Replace the configuration atomically."""
        path = location()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            f.write(self.model_dump_json(indent=2).encode())
        Path(f.name).replace(path)

    def provider(self, uid: str) -> Provider:
        """Read legacy entries as Instagram Login."""
        return self.providers.get(uid, Provider.INSTAGRAM)

    def credential(self, uid: str) -> str:
        """Keep legacy keyring keys and isolate Unified credentials."""
        return "unified-" + uid if self.provider(uid) == Provider.UNIFIED else uid

    async def add(
        self, token: str, provider: Provider = Provider.INSTAGRAM, account: str | None = None
    ) -> str:
        """Verify the token before writing credentials."""
        token = token.strip()
        if not token or not token.isascii() or any(c.isspace() for c in token):
            msg = "Paste only the access token without spaces."
            raise Error(msg)
        name = handle(account.removeprefix("@")) if account is not None else None
        if provider == Provider.UNIFIED:
            username, uid = await resolve(token, name)
        else:
            username, uid = await instagram_identity(token)
        if name and name != username:
            msg = "The requested account does not match this token."
            raise Error(msg)
        return self.store(username, uid, provider, token)

    def store(self, name: str, uid: str, provider: Provider, token: str) -> str:
        """Record a verified connection without changing other accounts."""
        if uid in self.accounts.values() and self.provider(uid) != provider:
            msg = "This ID uses a different provider. Remove the old connection explicitly."
            raise Error(msg)
        if name in self.accounts and self.accounts[name] != uid:
            msg = "Username belongs to a different account. Remove the old account explicitly."
            raise Error(msg)
        self.providers[uid] = provider
        keyring.set_password(SERVICE, self.credential(uid), token)
        if keyring.get_password(SERVICE, self.credential(uid)) != token:
            msg = "Unable to save token to keyring."
            raise Error(msg)
        for old, previous in list(self.accounts.items()):
            if previous == uid and old != name:
                del self.accounts[old]
                if self.default == old:
                    self.default = name
        if provider == Provider.INSTAGRAM:
            self.refresh_after[uid] = time.time() + 86400
        self.accounts[name] = uid
        self.save()
        return name

    def select(self, name: str | None) -> str:
        """Resolve exactly one owner without guessing."""
        if not self.accounts:
            msg = "Connect an account with instagram-mcp account add."
            raise Error(msg)
        chosen = name if name is not None else self.default
        if chosen is None:
            if len(self.accounts) != 1:
                msg = "Specify account or set a default."
                raise Error(msg)
            chosen = next(iter(self.accounts))
        if chosen not in self.accounts:
            msg = "Unknown account."
            raise Error(msg)
        return self.accounts[chosen]

    def client(self, name: str | None) -> Graph:
        """Retrieve the selected credential for one tool call."""
        uid = self.select(name)
        secret = keyring.get_password(SERVICE, self.credential(uid))
        if not secret:
            msg = "Missing token. Run instagram-mcp account add."
            raise Error(msg)
        return Graph(secret, uid, self.provider(uid))

    def remove(self, name: str) -> None:
        """Disconnect an account."""
        uid = self.select(name)
        keyring.delete_password(SERVICE, self.credential(uid))
        self.providers.pop(uid, None)
        del self.accounts[name]
        self.refresh_after.pop(uid, None)
        if name == self.default:
            self.default = None
        self.save()

    async def refresh(self, name: str) -> None:
        """Renew a long-lived token before its expiration."""
        graph = self.client(name)
        result = await graph.request("", refresh=True)
        token = result.get("access_token")
        ttl = result.get("expires_in")
        if not isinstance(token, str) or not token or not isinstance(ttl, int):
            msg = "Invalid refresh response. Check your long-lived token."
            raise Error(msg)
        latest = Settings.load()
        if latest.client(name) != graph:
            msg = "Account changed during refresh."
            raise Error(msg)
        keyring.set_password(SERVICE, graph.uid, token)
        latest.refresh_after[graph.uid] = time.time() + max(86400, ttl - 7 * 86400)
        latest.save()


async def instagram_identity(token: str) -> tuple[str, str]:
    """Read the Instagram Login identity."""
    profile = await Graph(token).request("me", {"fields": PROFILE})
    uid = str(profile.get("user_id", ""))
    name = profile.get("username")
    if not uid.isdecimal() or not isinstance(name, str) or not name:
        msg = "Instagram did not return a professional account."
        raise Error(msg)
    return handle(name), uid
