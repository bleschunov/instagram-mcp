"""Authenticated Instagram API requests with bounded, read-only retries."""

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from http import HTTPStatus

import httpx

READ_DELAYS = (0, 0.25, 0.5, 1)
INVALID_TOKEN = 190
type Data = dict[str, object]
HOST = "https://graph.instagram.com"
VERSION = "v27.0"
PROFILE = "user_id,username,account_type"
UNKNOWN = "unknown_outcome: verify on Instagram before retrying to avoid a duplicate."


class Provider(StrEnum):
    """Select the token family explicitly. Never probe a second host."""

    INSTAGRAM = "instagram"
    UNIFIED = "unified"


class Error(Exception):
    """A safe user-facing diagnostic."""

    def __init__(self, message: str, code: str = "operation_failed", **details: object) -> None:
        """Attach a stable code and public metadata."""
        super().__init__(message)
        self.code = code
        self.details = details


class UnknownOutcomeError(Error):
    """A mutation may have completed without a response."""

    def __init__(self) -> None:
        """Instruct the caller to verify instead of replaying."""
        super().__init__(UNKNOWN, "unknown_outcome")


def failure(response: httpx.Response, data: Data, *, write: bool) -> Error:
    """Translate Meta errors without forwarding arbitrary API text."""
    detail = data.get("error")
    code = detail.get("code") if isinstance(detail, dict) else None
    if code == INVALID_TOKEN or response.status_code == HTTPStatus.UNAUTHORIZED:
        subcode = detail.get("error_subcode") if isinstance(detail, dict) else None
        return Error(
            f"Token expired or invalid (HTTP {response.status_code}, Meta "
            f"{code if isinstance(code, int) else 'unknown'}, subcode "
            f"{subcode if isinstance(subcode, int) else 'unknown'}). "
            "Check the login provider and run instagram-mcp account add with --provider.",
            "token_invalid",
        )
    if response.status_code == HTTPStatus.TOO_MANY_REQUESTS or code in {4, 17, 32, 613, 80002}:
        wait = response.headers.get("Retry-After", "unknown")
        return Error(
            f"Rate limited. Retry-After: {wait}.",
            "rate_limited",
            retry_after=wait,
            usage=response.headers.get("x-app-usage"),
        )
    if code in {10, 200, 3} or response.status_code == HTTPStatus.FORBIDDEN:
        return Error(
            "Permission denied. Check account type, app scopes and object access.",
            "permission_denied",
        )
    if write and response.is_server_error:
        result: Error = UnknownOutcomeError()
    else:
        number = code if isinstance(code, int) else response.status_code
        message = f"Instagram rejected the request ({number}). Check object and parameters."
        result = Error(message, "meta_rejected", meta_code=number)
    return result


@dataclass
class Graph:
    """One account's Graph API session."""

    token: str = field(repr=False)
    uid: str = "me"
    provider: Provider = Provider.INSTAGRAM

    @property
    def unified(self) -> bool:
        """Whether this credential represents a business system user."""
        return self.provider == Provider.UNIFIED

    @property
    def profile_path(self) -> str:
        """Unified Login requires the assigned professional account ID."""
        if self.unified and not self.uid.isdecimal():
            msg = "Select a numeric Instagram account ID first."
            raise Error(msg)
        return self.uid if self.unified else "me"

    async def profile(self, *, expanded: bool = False) -> Data:
        """Read the account using fields supported by its provider."""
        fields = "id,username" if self.unified else PROFILE + ",id"
        if expanded:
            fields += ",name,biography,website,followers_count,follows_count,media_count"
            fields += ",profile_picture_url"
        data = await self.request(self.profile_path, {"fields": fields})
        if self.unified and str(data.get("id")) != self.uid:
            msg = "Instagram returned a different account ID."
            raise Error(msg)
        return data

    async def quota(self) -> int:
        """Check publishing access without creating a container."""
        data = await self.request(f"{self.uid}/content_publishing_limit", {"fields": "quota_usage"})
        rows = data.get("data")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            usage = rows[0].get("quota_usage")
            if isinstance(usage, int) and not isinstance(usage, bool) and usage >= 0:
                return usage
        msg = "Missing publishing limit data."
        raise Error(msg)

    async def request(
        self, path: str, params: Data | None = None, method: str = "GET", *, refresh: bool = False
    ) -> Data:
        """Keep credentials on the fixed Meta origin and never replay a write."""
        host = "https://graph.facebook.com" if self.unified else HOST
        url = f"{host}/{VERSION}/{path}"
        headers = {"Authorization": f"Bearer {self.token}"}
        query = {k: str(v) for k, v in (params or {}).items() if v is not None}
        if refresh and self.unified:
            msg = "Reconnect with account add --provider unified. Instagram refresh is unsupported."
            raise Error(msg)
        if refresh:
            url = f"{HOST}/refresh_access_token"
            query = {"grant_type": "ig_refresh_token", "access_token": self.token}
            headers = {}
        write = method != "GET" or refresh
        async with httpx.AsyncClient(timeout=30) as client:
            for delay in READ_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                try:
                    response = await client.request(
                        method,
                        url,
                        headers=headers,
                        params=query if method == "GET" else None,
                        json=params if method == "POST" else None,
                    )
                except httpx.TransportError:
                    if write:
                        raise UnknownOutcomeError from None
                    continue
                if not response.is_server_error or write:
                    break
            else:
                msg = "Instagram unavailable after three retries."
                raise Error(msg)
        return decoded(response, write=write, refresh=refresh)


def decoded(response: httpx.Response, *, write: bool, refresh: bool) -> Data:
    """Normalize transport responses before exposing them to tools."""
    try:
        data = response.json()
    except ValueError:
        data = None
    if not response.is_success or (isinstance(data, dict) and "error" in data):
        raise failure(response, data if isinstance(data, dict) else {}, write=write)
    if not isinstance(data, dict):
        raise UnknownOutcomeError() if write else Error("Invalid Instagram response.")
    if not refresh:
        clean_links(data)
    return data


def clean_links(value: object) -> None:
    """Discard paging links (including nested access tokens) and retain opaque cursors."""
    if isinstance(value, list):
        for item in value:
            clean_links(item)
    elif isinstance(value, dict):
        paging = value.pop("paging", None)
        if isinstance(paging, dict) and paging.get("next"):
            value["cursor"] = paging.get("cursors", {}).get("after")
        for key in set(value) - PUBLIC_FIELDS:
            del value[key]
        for child in value.values():
            clean_links(child)


# Only fields consumed by the tools or documented to their callers.
PUBLIC_FIELDS = frozenset(
    [
        "media",
        "owner",
        "quota_usage",
        "id",
        "user_id",
        "username",
        "profile_pic",
        "follower_count",
        "is_user_follow_business",
        "is_business_follow_user",
        "is_verified_user",
        "account_type",
        "name",
        "biography",
        "website",
        "followers_count",
        "follows_count",
        "media_count",
        "profile_picture_url",
        "media_type",
        "media_product_type",
        "caption",
        "permalink",
        "timestamp",
        "media_url",
        "thumbnail_url",
        "like_count",
        "comments_count",
        "children",
        "data",
        "cursor",
        "permission",
        "status",
        "text",
        "from",
        "hidden",
        "replies",
        "parent_id",
        "updated_time",
        "participants",
        "created_time",
        "to",
        "message",
        "attachments",
        "image_data",
        "video_data",
        "file_url",
        "mime_type",
        "size",
        "url",
        "preview_url",
        "width",
        "height",
        "recipient_id",
        "message_id",
        "success",
        "status_code",
        "period",
        "values",
        "value",
        "end_time",
        "total_value",
        "title",
        "description",
        "breakdowns",
        "dimension_keys",
        "results",
        "dimension_values",
    ]
)
