"""Typed Instagram operations and their public contracts."""

import asyncio
import tempfile
from pathlib import Path
from typing import Annotated, ClassVar, Literal, override

import httpx
from pydantic import BaseModel, Field

from instagram_mcp.graph import READ_DELAYS, Data, Error, Graph


class Tool(BaseModel, extra="forbid", strict=True):
    """A request scoped to one connected account."""

    account: str | None = None
    scope: ClassVar[str] = "basic"

    async def execute(self, graph: Graph) -> Data:
        """Execute one operation."""
        raise NotImplementedError


class Profile(Tool):
    """Read the current connected professional profile."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Fetch public counters and profile information."""
        return await graph.profile(expanded=True)


TOOLS: dict[str, type[Tool]] = {"get_profile": Profile}


async def granted_scopes(graph: Graph) -> set[str]:
    """Conservatively report verified capabilities if system-user grants are unavailable."""
    try:
        grants = await graph.request("me/permissions")
    except Error as exc:
        if not graph.unified or exc.code not in {"permission_denied", "meta_rejected"}:
            raise
        grants = {}
    rows = grants.get("data")
    prefix = "instagram_" if graph.unified else "instagram_business_"
    scopes = {
        row["permission"].removeprefix(prefix)
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict)
        and row.get("status") == "granted"
        and isinstance(row.get("permission"), str)
        and row["permission"].startswith(prefix)
    }
    if graph.unified:
        # The caller already verified the selected profile. Confirm asset-level publishing.
        scopes.add("basic")
        scopes.discard("content_publish")
        try:
            await graph.quota()
        except Error as exc:
            if exc.code not in {"permission_denied", "meta_rejected"}:
                raise
        else:
            scopes.add("content_publish")
    return scopes


class Capabilities(Tool):
    """Show tools permitted by the selected account's current Instagram scopes."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Check actual grants rather than assuming app-wide permissions."""
        profile = await graph.profile()
        scopes = await granted_scopes(graph)
        available = ["get_capabilities"]
        for name, tool in TOOLS.items():
            if tool is Capabilities or tool.scope not in scopes:
                continue
            if (
                name == "publish_story"
                and not graph.unified
                and str(profile.get("account_type")).upper() != "BUSINESS"
            ):
                continue
            available.append(name)
        return {
            "username": profile["username"],
            "available": available,
            "provider": graph.provider.value,
            "verified_scopes": sorted(scopes),
            "account_type": profile.get("account_type"),
        }


TOOLS["get_capabilities"] = Capabilities

type Identifier = Annotated[str, Field(pattern=r"^[0-9]+$", max_length=128)]
MEDIA = (
    "id,media_type,media_product_type,caption,permalink,timestamp,username,"
    "media_url,thumbnail_url,like_count,comments_count,children{id,media_type,media_url,thumbnail_url}"
)


class Page(Tool):
    """Fetch one page without following credential-bearing paging URLs."""

    limit: int = Field(20, ge=1, le=100)
    cursor: str | None = None

    async def page(self, graph: Graph, path: str, fields: str, **extra: str) -> Data:
        """Expose an opaque cursor only when another page is available."""
        result = await graph.request(
            path, {"fields": fields, "limit": self.limit, "after": self.cursor, **extra}
        )
        return {"items": result["data"], "cursor": result.get("cursor")}


class MediaList(Page):
    """List the selected account's posts and Reels."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Fetch one media page."""
        return await self.page(graph, f"{graph.uid}/media", MEDIA)


class Media(Tool):
    """Get one Instagram publication and its ordered carousel items."""

    media_id: Identifier

    @override
    async def execute(self, graph: Graph) -> Data:
        """Fetch a publication by ID."""
        return await graph.request(self.media_id, {"fields": MEDIA})


TOOLS.update(list_media=MediaList, get_media=Media)


class Stories(Page):
    """Read active Stories for the selected account."""

    @override
    async def execute(self, graph: Graph) -> Data:
        """Request current active media."""
        return await self.page(
            graph, f"{graph.uid}/stories", "id,media_type,media_url,thumbnail_url,timestamp"
        )


TOOLS["list_stories"] = Stories


class Download(Media):
    """Save media in a directory. For carousels use a zero-based item index."""

    output_path: str | None = None
    index: int = Field(0, ge=0)

    @override
    async def execute(self, graph: Graph) -> Data:
        """Stream to a new file and remove incomplete downloads."""
        data = await super().execute(graph)
        children = data.get("children")
        if isinstance(children, dict):
            items = children["data"]
            if self.index >= len(items):
                msg = "Carousel index out of bounds."
                raise Error(msg)
            data = items[self.index]
        elif self.index:
            msg = "Index requires a carousel."
            raise Error(msg)
        url = data.get("media_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            msg = "Media not available for download."
            raise Error(msg)
        directory = (
            await asyncio.to_thread(Path(self.output_path).expanduser)
            if self.output_path
            else await asyncio.to_thread(Path.home) / "Downloads" / "instagram-mcp"
        )
        directory = directory.resolve()
        ext = ".mp4" if data.get("media_type") == "VIDEO" else ".jpg"
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        async with httpx.AsyncClient() as client:
            for delay in READ_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                try:
                    async with client.stream("GET", url) as response:
                        if response.is_server_error:
                            continue
                        if not response.is_success:
                            msg = "Media not available for download."
                            raise Error(msg)
                        return await self.save(response, directory, ext)
                except httpx.TransportError:
                    continue
        msg = "Download unavailable after three retries."
        raise Error(msg)

    async def save(self, response: httpx.Response, directory: Path, ext: str) -> Data:
        """Leave only complete files on disk."""
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=f"{self.media_id}-", suffix=ext, delete=False
        ) as f:
            try:
                async for chunk in response.aiter_bytes():
                    await asyncio.to_thread(f.write, chunk)
                f.flush()
            except BaseException:
                f.close()
                await asyncio.to_thread(Path(f.name).unlink)
                raise
        if not (await asyncio.to_thread(Path(f.name).stat)).st_size:
            await asyncio.to_thread(Path(f.name).unlink)
            msg = "Empty download."
            raise Error(msg)
        return {"path": f.name}


TOOLS["download_media"] = Download

type Metric = Annotated[str, Field(pattern="^[a-z_]+$")]


class Insights(Tool):
    """Requested Instagram metrics."""

    scope: ClassVar[str] = "manage_insights"
    metrics: list[Metric] = Field(default=["reach"], min_length=1)

    async def report(self, graph: Graph, uid: str, **options: object) -> Data:
        """Distinguish missing data from zero values."""
        response = await graph.request(
            f"{uid}/insights", {"metric": ",".join(self.metrics), **options}
        )
        return {"id": uid, "metrics": response["data"], **options}


class AccountInsights(Insights):
    """Read account metrics. Use Unix timestamps for since and until."""

    period: Literal["day", "week", "days_28", "month", "lifetime", "total_over_range"] = "day"
    since: int | None = None
    until: int | None = None
    metric_type: Literal["time_series", "total_value"] | None = None
    breakdown: Metric | None = None
    timeframe: Metric | None = None

    @override
    async def execute(self, graph: Graph) -> Data:
        """Query one time range."""
        if self.since is not None and self.until is not None and self.since >= self.until:
            msg = "Invalid period. since must precede until."
            raise Error(msg)
        return await self.report(
            graph, graph.uid, **self.model_dump(exclude={"account", "metrics"}, exclude_none=True)
        )


class MediaInsights(Insights):
    """Read metrics for one publication."""

    media_id: Identifier

    @override
    async def execute(self, graph: Graph) -> Data:
        """Fetch the metrics allowed for this media type."""
        return await self.report(graph, self.media_id)


TOOLS.update(get_account_insights=AccountInsights, get_media_insights=MediaInsights)
