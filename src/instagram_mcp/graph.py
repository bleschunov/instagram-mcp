"""Authenticated Instagram Login requests with bounded, read-only retries."""

import asyncio
from dataclasses import dataclass, field
from http import HTTPStatus

import httpx

INVALID_TOKEN = 190
type Data = dict[str, object]
HOST = "https://graph.instagram.com"
VERSION = "v27.0"
PROFILE = "user_id,username,account_type"
UNKNOWN = "unknown_outcome: verify on Instagram before retrying to avoid a duplicate."


class Error(Exception):
    """A safe user-facing diagnostic."""


def failure(response: httpx.Response, data: Data, *, write: bool) -> Error:
    """Translate Meta errors without forwarding arbitrary API text."""
    detail = data.get("error")
    code = detail.get("code") if isinstance(detail, dict) else None
    if code == INVALID_TOKEN or response.status_code == HTTPStatus.UNAUTHORIZED:
        return Error("Token expired or invalid. Run instagram-mcp account add.")
    if response.status_code == HTTPStatus.TOO_MANY_REQUESTS or code in {4, 17, 32, 613, 80002}:
        wait = response.headers.get("Retry-After", "unknown")
        return Error(f"Rate limited. Retry-After: {wait}.")
    if code in {10, 200, 3} or response.status_code == HTTPStatus.FORBIDDEN:
        return Error("Permission denied. Check account type, app scopes and object access.")
    if write and response.is_server_error:
        message = UNKNOWN
    else:
        number = code if isinstance(code, int) else response.status_code
        message = f"Instagram rejected the request ({number}). Check object and parameters."
    return Error(message)


@dataclass
class Graph:
    """One account's Graph API session."""

    token: str = field(repr=False)
    uid: str = "me"

    async def request(
        self, path: str, params: Data | None = None, method: str = "GET", *, refresh: bool = False
    ) -> Data:
        """Keep credentials on the fixed Meta origin and never replay a write."""
        url = f"{HOST}/{VERSION}/{path}"
        headers = {"Authorization": f"Bearer {self.token}"}
        query = {k: str(v) for k, v in (params or {}).items() if v is not None}
        if refresh:
            url = f"{HOST}/refresh_access_token"
            query = {"grant_type": "ig_refresh_token", "access_token": self.token}
            headers = {}
        write = method != "GET" or refresh
        async with httpx.AsyncClient(timeout=30) as client:
            for delay in (0, 0.25, 0.5, 1):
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
                        raise Error(UNKNOWN) from None
                    continue
                if not response.is_server_error or write:
                    break
            else:
                msg = "Instagram unavailable after three retries."
                raise Error(msg)
        try:
            data = response.json()
        except ValueError:
            data = None
        if not response.is_success or (isinstance(data, dict) and "error" in data):
            raise failure(response, data if isinstance(data, dict) else {}, write=write)
        if not isinstance(data, dict):
            raise Error(UNKNOWN if write else "Invalid Instagram response.")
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
        for child in value.values():
            clean_links(child)
