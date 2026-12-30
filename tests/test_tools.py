"""Exercise the installed server over stdio."""

import asyncio
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent
from PIL import Image

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


CLI = os.environ.get("INSTAGRAM_TEST_CLI", str(Path(sys.executable).with_name("instagram-mcp")))


@pytest.fixture
async def client(env: dict[str, str], tmp_path: Path) -> AsyncIterator[ClientSession]:
    await asyncio.to_thread(
        subprocess.run,
        [CLI, "account", "add"],
        input="first-token\n",
        env=env,
        text=True,
        check=True,
    )
    params = StdioServerParameters(command=CLI, args=["serve"], env=env)
    with (tmp_path / "log").open("w") as log:
        async with (
            stdio_client(params, errlog=log) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            yield session
    logs = (tmp_path / "log").read_text()
    assert "first-token" not in logs
    assert "private message" not in logs


async def call(client: ClientSession, name: str, **params: object) -> dict[str, object]:
    result = await client.call_tool(name, params)
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


async def error(client: ClientSession, name: str, **params: object) -> str:
    result = await client.call_tool(name, params)
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["message"] == result.content[0].text  # type: ignore[union-attr]
    item = result.content[0]
    assert isinstance(item, TextContent)
    return item.text


async def test_profile(client: ClientSession) -> None:
    assert (await call(client, "get_profile"))["username"] == "alice"
    assert "Unknown" in await error(client, "get_profile", account="not-connected")


async def test_caps(client: ClientSession, tmp_path: Path) -> None:
    names = {tool.name for tool in (await client.list_tools()).tools}
    assert names.isdisjoint(
        {"follow", "like", "search_profiles", "delete_media", "schedule_post", "request"}
    )
    assert "get_profile" in (await call(client, "get_capabilities"))["available"]  # type: ignore[operator]
    (tmp_path / "permissions").write_text("[]")
    assert (await call(client, "get_capabilities"))["available"] == ["get_capabilities"]


async def test_media(client: ClientSession) -> None:
    first = await call(client, "list_media")
    assert first == {"items": [{"id": "33"}], "cursor": "next"}
    assert (await call(client, "list_media", cursor="next"))["items"] == []
    assert (await call(client, "get_media", media_id="33"))["id"] == "33"
    assert "Invalid" in await error(client, "get_media", media_id="../me")
    assert "Rate" in await error(client, "get_media", media_id="429")
    assert "retries" in await error(client, "get_media", media_id="503")


async def test_stories(client: ClientSession) -> None:
    assert (await call(client, "list_stories"))["items"] == []
    assert "Permission" in await error(client, "get_media", media_id="403")


async def test_download(client: ClientSession, tmp_path: Path) -> None:
    result = await call(client, "download_media", media_id="33", output_path=str(tmp_path))
    path = Path(str(result["path"]))
    assert path.parent == tmp_path
    assert await asyncio.to_thread(path.read_bytes) == b"test photo"
    assert "not available" in await error(
        client, "download_media", media_id="34", output_path=str(tmp_path)
    )


async def test_insights(client: ClientSession) -> None:
    assert (await call(client, "get_account_insights", metrics=["reach"]))["metrics"] == [
        {"name": "reach", "values": [{"value": 0}]}
    ]
    assert (await call(client, "get_media_insights", media_id="33", metrics=["views"]))[
        "metrics"
    ] == []
    assert "period" in await error(client, "get_account_insights", since=10, until=5)


def photo(tmp_path: Path) -> str:

    path = tmp_path / "photo.jpg"
    Image.new("RGB", (480, 480)).save(path)
    return str(path)


async def test_validation(client: ClientSession, tmp_path: Path) -> None:
    image = photo(tmp_path)
    assert (await call(client, "publish_photo", path=image, dry_run=True))["valid"]
    assert "file" in await error(
        client, "publish_photo", path="https://example.org/test", dry_run=True
    )
    assert "JPEG" in await error(
        client, "publish_photo", path=str(tmp_path / "config.json"), dry_run=True
    )
    assert "scheduled" in await error(client, "publish_photo", path=image, scheduled_at="tomorrow")


def configure(tmp_path: Path) -> None:

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {**json.loads(config.read_text()), "public_url": "https://test.invalid", "port": port}
        )
    )


async def test_publish(client: ClientSession, tmp_path: Path) -> None:
    configure(tmp_path)
    args = {"path": photo(tmp_path), "caption": "hello"}
    assert (await call(client, "publish_photo", **args))["id"] == "88"
    (tmp_path / "disconnect").touch()
    assert "unknown_outcome" in await error(client, "publish_photo", **args)
    (tmp_path / "published").touch()
    assert (tmp_path / "writes").read_text().splitlines() == ["publish", "publish"]
    assert (await call(client, "publish_photo", **args))["status"] == "published"


@pytest.fixture
def video(tmp_path: Path) -> str:
    path = tmp_path / "test.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=320x480:duration=3",
            "-vcodec",
            "libx264",
            str(path),
        ],
        check=True,
    )
    return str(path)


async def test_reel(client: ClientSession, tmp_path: Path, video: str) -> None:
    configure(tmp_path)
    cover = photo(tmp_path)
    args = {"path": video, "cover": cover, "share_to_feed": True}
    assert (await call(client, "publish_reel", **args))["id"] == "88"
    assert "video" in await error(client, "publish_reel", path=cover, dry_run=True)


async def test_album(client: ClientSession, tmp_path: Path, video: str) -> None:
    configure(tmp_path)
    images = [photo(tmp_path), video]
    assert (await call(client, "publish_carousel", paths=images))["id"] == "88"
    assert "item 2" in await error(client, "publish_carousel", paths=[video, "missing"])


async def test_story(client: ClientSession, tmp_path: Path, video: str) -> None:
    configure(tmp_path)
    for asset in [photo(tmp_path), video]:
        assert (await call(client, "publish_story", path=asset))["id"] == "88"
    assert "caption" in await error(client, "publish_story", path=video, caption="unexpected")


async def test_extras(client: ClientSession, tmp_path: Path) -> None:
    configure(tmp_path)
    image = photo(tmp_path)
    assert (
        await call(
            client,
            "publish_photo",
            path=image,
            caption="hello",
            alt_text="example",
            collaborators=["bob"],
            location_id="45",
            is_ai_generated=True,
        )
    )["id"] == "88"
    assert "collaborators" in await error(
        client, "publish_photo", path=image, collaborators=["x"] * 4
    )


async def test_comments(client: ClientSession) -> None:
    assert (await call(client, "list_comments", media_id="33"))["items"] == [{"id": "44"}]
    assert (await call(client, "reply_to_comment", comment_id="44", message="hello"))["id"] == "45"
    for hide in [True, False]:
        assert (await call(client, "hide_comment", comment_id="44", hide=hide))["success"]
    assert (await call(client, "delete_comment", comment_id="44"))["success"]
    assert (await call(client, "set_comments_enabled", media_id="33", enabled=False))["success"]


async def test_dialogs(client: ClientSession) -> None:
    assert (await call(client, "list_conversations"))["items"] == [{"id": "t_42"}]
    assert (await call(client, "list_messages", conversation_id="t_42"))["items"] == [
        {"message": "private message"}
    ]


async def test_send(client: ClientSession, tmp_path: Path) -> None:
    configure(tmp_path)
    assert (await call(client, "send_message", recipient_id="55", text="private message"))[
        "message_id"
    ] == "66"
    assert (
        await call(client, "send_attachment", recipient_id="55", kind="image", path=photo(tmp_path))
    )["message_id"] == "66"
    assert (await call(client, "mark_seen", recipient_id="55"))["success"]
    assert "unknown_outcome" in await error(
        client, "send_message", recipient_id="55", text="timeout"
    )


async def test_multiple(client: ClientSession, env: dict[str, str]) -> None:
    await asyncio.to_thread(
        subprocess.run,
        [CLI, "account", "add"],
        input="second-token\n",
        env=env,
        text=True,
        check=True,
    )
    assert "Specify" in await error(client, "get_profile")
    assert (await call(client, "get_profile", account="bob"))["username"] == "bob"
    await asyncio.to_thread(
        subprocess.run, [CLI, "account", "default", "alice"], env=env, check=True
    )
    assert (await call(client, "get_profile"))["username"] == "alice"


async def test_tunnel(client: ClientSession, tmp_path: Path) -> None:
    fake = tmp_path / "cloudflared"
    fake.write_text("""#!/bin/sh
echo "$4" > "$TEST_HOME/origin"
echo "https://example.trycloudflare.com" >&2
echo "Registered tunnel connection" >&2
exec sleep 20
""")
    fake.chmod(0o700)
    assert (await call(client, "publish_photo", path=photo(tmp_path)))["id"] == "88"
    origin = (tmp_path / "origin").read_text().strip()
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", int(origin.rsplit(":", 1)[1]))


async def test_constraints(client: ClientSession, tmp_path: Path, video: str) -> None:
    path = tmp_path / "tiny.jpg"
    Image.new("RGB", (40, 40)).save(path)
    assert "width" in await error(client, "publish_photo", path=str(path))
    assert "image" in await error(
        client, "publish_carousel", paths=[video, video], item_alt_text={"1": "alt"}
    )
    assert "thumb_offset" in await error(
        client, "publish_reel", path=video, cover=photo(tmp_path), thumb_offset=10
    )
    assert (await call(client, "publish_story", path=video, dry_run=True))["valid"]
    assert (await call(client, "publish_carousel", paths=[video, photo(tmp_path)], dry_run=True))[
        "valid"
    ]


async def test_paging(client: ClientSession, tmp_path: Path) -> None:
    assert "private" not in str(await call(client, "get_media", media_id="35"))
    assert "bounds" in await error(client, "download_media", media_id="35", index=1)
    assert "Index" in await error(client, "download_media", media_id="33", index=1)
    result = await call(client, "download_media", media_id="35", output_path=str(tmp_path))
    assert str(result["path"]).endswith(".jpg")


async def test_refresh_at_start(env: dict[str, str], tmp_path: Path) -> None:
    await asyncio.to_thread(
        subprocess.run,
        [CLI, "account", "add"],
        input="first-token\n",
        env=env,
        text=True,
        check=True,
    )
    config = tmp_path / "config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "refresh_after": {"11": 0}}))
    params = StdioServerParameters(command=CLI, args=["serve"], env=env)
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        async with asyncio.timeout(4):
            while (await call(session, "get_profile")).get("name") != "Refreshed":  # noqa: ASYNC110 - external process
                await asyncio.sleep(0.05)


async def test_expiry(client: ClientSession, tmp_path: Path) -> None:
    configure(tmp_path)
    (tmp_path / "advance").touch()
    assert "unknown_outcome" in await error(client, "publish_photo", path=photo(tmp_path))


async def test_replies(client: ClientSession) -> None:
    assert (await call(client, "list_replies", comment_id="44", cursor="next"))["items"] == [
        {"id": "45"}
    ]


async def test_contact(client: ClientSession) -> None:
    profile = await call(client, "get_contact_profile", recipient_id="55")
    assert profile == {"username": "visitor", "follower_count": 3}
    assert "Permission" in await error(client, "get_contact_profile", recipient_id="403")


async def test_story_aspect(client: ClientSession, tmp_path: Path) -> None:
    result = await call(client, "publish_story", path=photo(tmp_path), dry_run=True)
    assert "9:16" in str(result["warnings"])


async def test_unified_publish(client: ClientSession, env: dict[str, str], tmp_path: Path) -> None:
    await asyncio.to_thread(
        subprocess.run,
        [CLI, "account", "add", "--provider", "unified", "--account", "carol"],
        input="unified-shared\n",
        env=env,
        text=True,
        check=True,
    )
    configure(tmp_path)
    assert "Specify" in await error(client, "get_profile")
    assert (await call(client, "get_profile", account="alice"))["username"] == "alice"
    assert (await call(client, "get_profile", account="carol"))["id"] == "99"
    assert not (await call(client, "list_media", account="carol"))["items"]
    assert not (await call(client, "list_conversations", account="carol"))["items"]
    caps = await call(client, "get_capabilities", account="carol")
    assert caps["verified_scopes"] == ["basic", "content_publish"]
    assert "publish_reel" in str(caps["available"])
    (tmp_path / "grants").touch()
    (tmp_path / "deny-publishing").touch()
    caps = await call(client, "get_capabilities", account="carol")
    assert caps["verified_scopes"] == ["basic", "manage_insights"]
    assert "publish_reel" not in str(caps["available"])
    (tmp_path / "deny-publishing").unlink()
    args = {"account": "carol", "path": photo(tmp_path)}
    assert (await call(client, "get_media", account="carol", media_id="25"))["id"] == "25"
    assert "ownership" in await error(client, "delete_comment", account="carol", comment_id="54")
    before = (tmp_path / "unified-requests").read_text()
    assert "DELETE" not in before
    assert (await call(client, "publish_photo", **args, dry_run=True))["valid"]
    assert (tmp_path / "unified-requests").read_text() == before
    assert (await call(client, "publish_photo", **args))["id"] == "88"
    assert (tmp_path / "unified-requests").read_text().splitlines()[-3:] == [
        "POST 99/media",
        "GET 77",
        "POST 99/media_publish",
    ]
