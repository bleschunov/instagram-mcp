"""Local Instagram command line."""

import asyncio
from typing import Annotated

import typer

from instagram_mcp.config import Settings
from instagram_mcp.graph import Error, Graph, Provider
from instagram_mcp.log import configure_logging
from instagram_mcp.unified import assigned, handle

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
accounts = typer.Typer(no_args_is_help=True)
app.add_typer(accounts, name="account", help="Manage Instagram accounts.")


def main() -> None:
    """Run the CLI."""
    configure_logging()
    try:
        app()
    except Error as exc:
        typer.echo(str(exc), err=True)
        raise SystemExit(1) from None
    except Exception:  # noqa: BLE001 - avoid exposing third-party exception details
        typer.echo("Check configuration, credentials and keyring availability.", err=True)
        raise SystemExit(1) from None


@accounts.command()
def add(
    provider: Annotated[Provider, typer.Option()] = Provider.INSTAGRAM,
    account: Annotated[str | None, typer.Option(help="Expected Instagram username.")] = None,
) -> None:
    """Verify and store a token for one Instagram professional account."""
    token = typer.prompt("Access token", hide_input=True)
    typer.echo(asyncio.run(Settings.load().add(token, provider, account)))


@accounts.command()
def discover() -> None:
    """List assigned Unified Login usernames without saving the credential."""
    token = typer.prompt("Unified access token", hide_input=True).strip()
    names = asyncio.run(assigned(Graph(token, provider=Provider.UNIFIED)))
    if not names:
        msg = "No assigned Instagram accounts. Check the business portfolio and instagram_basic."
        raise Error(msg)
    for name in sorted(names):
        typer.echo(name)


async def diagnose(settings: Settings, account: str | None) -> None:
    """Check identity, one media page and the publishing permission via GET only."""
    client = settings.client(account)
    profile = await client.profile()
    username = handle(profile.get("username"))
    if settings.accounts.get(username) != client.uid or (
        not client.unified and str(profile.get("user_id")) != client.uid
    ):
        msg = "Account mismatch. Check the username and reconnect."
        raise Error(msg)
    typer.echo(f"account={username} provider={client.provider} profile=ok")
    media = await client.request(f"{client.uid}/media", {"fields": "id", "limit": 1})
    if not isinstance(media.get("data"), list):
        msg = "Could not verify the media list."
        raise Error(msg)
    typer.echo("media=ok")
    try:
        usage = await client.quota()
    except Error:
        scope = (
            "instagram_content_publish" if client.unified else "instagram_business_content_publish"
        )
        typer.echo(f"publishing=unverified check {scope}")
        raise
    typer.echo(f"publishing=ok quota_usage={usage} (read-only check)")


@accounts.command()
def doctor(username: Annotated[str | None, typer.Argument()] = None) -> None:
    """Check one connected account without posting, refreshing or opening a tunnel."""
    asyncio.run(diagnose(Settings.load(), username))


@accounts.command("list")
def show() -> None:
    """Show connected accounts. An asterisk marks the default."""
    settings = Settings.load()
    for name in settings.accounts:
        typer.echo(("* " if settings.default == name else "") + name)


@accounts.command()
def default(username: str) -> None:
    """Select the default for future operations."""
    settings = Settings.load()
    settings.select(username)
    settings.default = username
    settings.save()
    typer.echo(username)


@accounts.command()
def remove(username: str) -> None:
    """Disconnect one account."""
    Settings.load().remove(username)
    typer.echo(username)


@accounts.command()
def refresh(username: str) -> None:
    """Renew an eligible long-lived token."""
    asyncio.run(Settings.load().refresh(username))
    typer.echo(f"Refreshed {username}")


@app.command()
def serve() -> None:
    """Run the local stdio MCP server."""
    from instagram_mcp.server import run  # noqa: PLC0415 - CLI does not load MCP

    asyncio.run(run())
