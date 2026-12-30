"""Validate local content before sending it to Instagram."""

import asyncio
import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self, override

from PIL import Image
from pydantic import BaseModel, Field, model_validator

from instagram_mcp.delivery import expose
from instagram_mcp.graph import Data, Error, Graph, UnknownOutcomeError
from instagram_mcp.tools import Identifier, Tool


def local(value: str) -> Path:
    """Resolve only regular local files."""
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        msg = "Expected a readable local file."
        raise Error(msg)
    return path


def check_range(label: str, value: float, low: float, high: float) -> None:
    """Explain both the measurement and the constraint."""
    if not low <= value <= high:
        msg = f"{label} is {value:g}, expected {low:g} to {high:g}."
        raise Error(msg)


def jpeg(path: Path, *, feed: bool = True) -> list[str]:
    """Inspect the actual JPEG rather than trusting a file extension."""
    check_range("JPEG size (bytes)", path.stat().st_size, 1, 8_000_000)
    try:
        with Image.open(path, formats=["JPEG"]) as image:
            width, height = image.size
            if feed:
                check_range("width", width, 320, 1440)
                check_range("aspect ratio", width / height, 0.8, 1.91)
            image.load()
            if not feed and width * 16 != height * 9:
                return [f"{width}x{height}: Instagram recommends 9:16 to avoid cropping."]
            return []
    except (OSError, Image.DecompressionBombError) as exc:
        msg = "Expected a valid JPEG file."
        raise Error(msg) from exc


MAX_HASH = 30
MAX_MENTIONS = 20
type Username = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.]{1,30}$")]


class Trial(BaseModel, extra="forbid"):
    """Trial Reel graduation policy."""

    graduation_strategy: Literal["MANUAL", "SS_PERFORMANCE"]


class Publication(Tool):
    """Shared scope and local validation result for every publication."""

    scope: ClassVar[str] = "content_publish"
    dry_run: bool = Field(
        default=False, description="Validate locally without opening a public link or publishing."
    )

    @staticmethod
    def validation(warnings: list[str] | None = None) -> Data:
        """Return local checks without promising remote success."""
        return {"valid": True, "warnings": warnings or []}


class Feed(Publication):
    """Shared options for Feed posts and Reels."""

    caption: str | None = Field(None, max_length=2200)
    collaborators: list[Username] | None = Field(None, min_length=1, max_length=3)
    location_id: Identifier | None = None
    is_ai_generated: bool | None = None

    @model_validator(mode="after")
    def validate_caption(self) -> Self:
        """Check mention and hashtag limits."""
        if self.caption and (
            self.caption.count("#") > MAX_HASH or self.caption.count("@") > MAX_MENTIONS
        ):
            msg = "Caption exceeds 30 hashtags or 20 mentions."
            raise ValueError(msg)
        return self

    def options(self) -> Data:
        """Forward only validated publication options."""
        return self.model_dump(
            exclude_none=True,
            exclude={"account", "dry_run", "path", "paths", "cover", "item_alt_text"},
        )


class Photo(Feed):
    """Publish one local JPEG immediately. Use dry_run for local validation only."""

    alt_text: str | None = Field(None, max_length=1000)

    path: str

    @override
    async def execute(self, graph: Graph) -> Data:
        """Validate before making the photo accessible."""
        path = await asyncio.to_thread(local, self.path)
        await asyncio.to_thread(jpeg, path)
        if self.dry_run:
            return self.validation()
        async with expose([path]) as urls:
            fields: Data = {"image_url": urls[0], **self.options()}
            return await publish(graph, fields)


async def container(graph: Graph, fields: Data) -> str:
    """Wait for server-side ingestion before final publication."""
    data = await graph.request(f"{graph.uid}/media", fields, "POST")
    cid = str(data.get("id", ""))
    if not cid.isdecimal():
        msg = "Instagram did not return a container ID."
        raise Error(msg)
    for attempt in range(6):
        if attempt:
            await asyncio.sleep(60)
        result = await graph.request(cid, {"fields": "status_code"})
        status = result.get("status_code")
        if status == "FINISHED":
            return cid
        if status != "IN_PROGRESS":
            msg = f"Media processing failed for container {cid}."
            raise Error(msg)
    msg = "Processing timed out before publication."
    raise Error(msg)


async def publish(graph: Graph, fields: Data) -> Data:
    """Commit a ready container once, reconciling lost acknowledgments."""
    cid = await container(graph, fields)
    try:
        result = await graph.request(f"{graph.uid}/media_publish", {"creation_id": cid}, "POST")
        if result.get("id"):
            return result
    except UnknownOutcomeError:
        pass
    try:
        state = await graph.request(cid, {"fields": "status_code"})
    except Error:
        raise UnknownOutcomeError from None
    if state.get("status_code") == "PUBLISHED":
        return {"status": "published", "container_id": cid}
    raise UnknownOutcomeError


def video(path: Path, *, story: bool = False) -> None:
    """Read local MP4/MOV metadata, never network resources."""
    if path.suffix.lower() not in {".mov", ".mp4"}:
        msg = "Expected a local MP4 or MOV video."
        raise Error(msg)
    check_range("video size (bytes)", path.stat().st_size, 1, 100_000_000 if story else 300_000_000)
    executable = shutil.which("ffprobe")
    if executable is None:
        msg = "Install ffprobe to validate video."
        raise Error(msg)
    try:
        probe = subprocess.run(  # noqa: S603 - fixed options and absolute local path
            [
                executable,
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=True,
            timeout=15,
        )
        info = json.loads(probe.stdout)
        stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        if stream["codec_name"] not in {"hevc", "h264"}:
            msg = "Expected H.264 or HEVC video."
            raise Error(msg)
        check_range("duration (s)", float(info["format"]["duration"]), 3, 60 if story else 900)
        check_range("width", stream["width"], 1, 1920)
        check_range("aspect ratio", stream["width"] / stream["height"], 0.1 if story else 0.01, 10)
        check_range("FPS", float(Fraction(stream["avg_frame_rate"])), 23, 60)
        check_range("video bitrate", int(stream.get("bit_rate", 0)), 0, 25_000_000)
        for audio in info["streams"]:
            if audio["codec_type"] == "audio":
                if audio["codec_name"] != "aac":
                    msg = "Expected AAC audio."
                    raise Error(msg)
                check_range("sample rate", int(audio["sample_rate"]), 1, 48000)
                check_range("channels", audio["channels"], 1, 2)
    except FileNotFoundError:
        msg = "Install ffprobe to validate video."
        raise Error(msg) from None
    except ValueError, KeyError, StopIteration, ZeroDivisionError, subprocess.SubprocessError:
        msg = "Expected a readable MP4 or MOV video."
        raise Error(msg) from None


class Reel(Feed):
    """Publish a local video as a Reel. The optional cover must be a local JPEG."""

    path: str
    cover: str | None = None
    share_to_feed: bool = False
    thumb_offset: int | None = Field(None, ge=0)
    audio_name: str | None = None
    trial_params: Trial | None = None

    @override
    async def execute(self, graph: Graph) -> Data:
        """Check all inputs before uploading."""
        paths = [await asyncio.to_thread(local, self.path)]
        await asyncio.to_thread(video, paths[0])
        warnings = []
        if self.cover:
            if self.thumb_offset is not None:
                msg = "Use either cover or thumb_offset."
                raise Error(msg)
            paths.append(await asyncio.to_thread(local, self.cover))
            warnings = await asyncio.to_thread(jpeg, paths[1], feed=False)
        if self.dry_run:
            return self.validation(warnings)
        async with expose(paths) as urls:
            fields = self.options()
            fields.update(media_type="REELS", video_url=urls[0])
            if self.cover:
                fields["cover_url"] = urls[1]
            return await publish(graph, fields)


def inspect_item(value: str, *, story: bool = False) -> tuple[Path, str, list[str]]:
    """Classify and validate a local item."""
    path = local(value)
    if path.suffix.lower() in {".mov", ".mp4"}:
        video(path, story=story)
        return path, "video_url", []
    return path, "image_url", jpeg(path, feed=not story)


class Carousel(Feed):
    """Publish 2 to 20 local JPEG and video files in the supplied order."""

    item_alt_text: dict[str, Annotated[str, Field(max_length=1000)]] = Field(default_factory=dict)
    paths: list[str] = Field(min_length=2, max_length=20)

    @override
    async def execute(self, graph: Graph) -> Data:
        """Process every child before publishing the album once."""
        items = []
        if set(self.item_alt_text) - {str(i) for i in range(1, len(self.paths) + 1)}:
            msg = "Use one-based carousel item numbers for item_alt_text."
            raise Error(msg)
        for index, value in enumerate(self.paths, 1):
            try:
                items.append(await asyncio.to_thread(inspect_item, value))
            except Error as exc:
                msg = f"Carousel item {index}: {exc}"
                raise Error(msg) from exc
            if str(index) in self.item_alt_text and items[-1][1] == "video_url":
                msg = f"Carousel item {index}: alternative text requires an image."
                raise Error(msg)
        if self.dry_run:
            return self.validation()
        ids: list[str] = []
        async with expose([path for path, _, _ in items]) as urls:
            for (_, kind, _), url in zip(items, urls, strict=True):
                fields: Data = {kind: url, "is_carousel_item": True}
                if kind == "video_url":
                    fields["media_type"] = "VIDEO"
                if text := self.item_alt_text.get(str(len(ids) + 1)):
                    fields["alt_text"] = text
                ids.append(await container(graph, fields))
            parent: Data = {"media_type": "CAROUSEL", "children": ",".join(ids)}
            parent.update(self.options())
            return await publish(graph, parent)


class Story(Publication):
    """Publish a local JPEG or a short video to business account Stories."""

    path: str

    @override
    async def execute(self, graph: Graph) -> Data:
        """Reject ineligible accounts before staging files."""
        path, kind, warnings = await asyncio.to_thread(inspect_item, self.path, story=True)
        if self.dry_run:
            return self.validation(warnings)
        if not graph.unified:
            profile = await graph.request("me", {"fields": "account_type"})
            if str(profile.get("account_type")).upper() != "BUSINESS":
                msg = "Stories require a business account."
                raise Error(msg)
        async with expose([path]) as urls:
            return await publish(graph, {"media_type": "STORIES", kind: urls[0]})
