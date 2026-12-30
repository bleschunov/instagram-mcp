"""Resolve an assigned Instagram account without selecting an arbitrary shared asset."""

import re

from instagram_mcp.graph import Error, Graph, Provider


def handle(value: object) -> str:
    """Validate a username before displaying or saving it."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.]{1,30}", value):
        msg = "Invalid or missing Instagram username."
        raise Error(msg)
    return value.lower()


async def assigned(client: Graph) -> dict[str, str]:
    """Read all assignment pages by opaque cursor, never by a returned URL."""
    accounts: dict[str, str] = {}
    seen: set[str] = set()
    after = None
    while True:
        page = await client.request(
            "me/assigned_instagram_accounts",
            {"fields": "id,username", "after": after},
        )
        rows = page.get("data")
        if not isinstance(rows, list):
            msg = "Expected assigned Instagram accounts from Unified Login."
            raise Error(msg)
        for row in rows:
            if not isinstance(row, dict) or not str(row.get("id")).isdecimal():
                msg = "Missing assigned Instagram account ID."
                raise Error(msg)
            name, uid = handle(row.get("username")), str(row["id"])
            if accounts.setdefault(name, uid) != uid:
                msg = "Conflicting Instagram account assignments."
                raise Error(msg)
        cursor = page.get("cursor")
        if cursor is None:
            return accounts
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            msg = "Invalid assigned account pagination."
            raise Error(msg)
        seen.add(cursor)
        after = cursor


async def resolve(token: str, name: str | None) -> tuple[str, str]:
    """Bind only the selected account and verify it with a direct profile read."""
    accounts = await assigned(Graph(token, provider=Provider.UNIFIED))
    if not accounts:
        msg = "No assigned Instagram accounts. Check the business portfolio and instagram_basic."
        raise Error(msg)
    if name is None and len(accounts) == 1:
        name = next(iter(accounts))
    if not name or name not in accounts:
        msg = "Choose --account from the assigned profiles: " + ", ".join(sorted(accounts))
        raise Error(msg)
    uid = accounts[name]
    profile = await Graph(token, uid, Provider.UNIFIED).profile()
    if handle(profile.get("username")) != name:
        msg = "Profile mismatch. Recheck the assigned account."
        raise Error(msg)
    return name, uid


async def verify_owner(client: Graph, arguments: dict[str, object]) -> None:
    """A portfolio token can span multiple profiles. Check direct object IDs."""
    media_id = arguments.get("media_id")
    if isinstance(comment_id := arguments.get("comment_id"), str):
        media = (await client.request(comment_id, {"fields": "media"})).get("media")
        media_id = media.get("id") if isinstance(media, dict) else None
        if not str(media_id).isdecimal():
            msg = "Cannot verify the parent media of this comment."
            raise Error(msg)
    if media_id is not None:
        owner = (await client.request(str(media_id), {"fields": "owner"})).get("owner")
        owner_id = owner.get("id") if isinstance(owner, dict) else owner
        if str(owner_id) != client.uid:
            msg = "Media ownership could not be verified for the selected account."
            raise Error(msg, "permission_denied")
