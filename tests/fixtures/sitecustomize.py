"""Isolated service doubles loaded only by the CLI subprocesses of this suite."""

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import aiohttp
import httpx
import keyring
import platformdirs

root = Path(os.environ["TEST_HOME"])
# Keep local HTTP transport doubles independent of host proxy packages.
patch("httpx._client.get_environment_proxies", return_value={}).start()
platformdirs.user_config_path = lambda *_args, **_kwargs: root


def credential(service: str, user: str) -> Path:
    return root / f"{service}-{user}.secret"


patch.object(keyring, "set_password", lambda s, u, t: credential(s, u).write_text(t)).start()
patch.object(
    keyring,
    "get_password",
    lambda s, u: credential(s, u).read_text() if credential(s, u).exists() else None,
).start()
patch.object(keyring, "delete_password", lambda s, u: credential(s, u).unlink()).start()


async def graph(_self: object, request: httpx.Request) -> httpx.Response:
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    if token.startswith("unified-"):
        return await unified(request, token)
    if request.url.host == "graph.facebook.com":
        msg = "Wrong host for Instagram Login."
        raise AssertionError(msg)
    return await instagram(request, token)


async def instagram(request: httpx.Request, token: str) -> httpx.Response:
    if (
        request.url.path == "/refresh_access_token"
        and request.url.params.get("access_token") == "first-token"
    ):
        return httpx.Response(200, json={"access_token": "renewed-token", "expires_in": 5184000})
    if token == "rejected-token":
        return httpx.Response(400, json={"error": {"code": 190}})
    if request.url.path.endswith("/permissions"):
        scopes = (
            json.loads((root / "permissions").read_text())
            if (root / "permissions").exists()
            else [
                "basic",
                "content_publish",
                "manage_insights",
                "manage_comments",
                "manage_messages",
            ]
        )
        return httpx.Response(
            200,
            json={
                "data": [
                    {"permission": "instagram_business_" + scope, "status": "granted"}
                    for scope in scopes
                ]
            },
        )
    if request.url.path.endswith("/me") and token:
        return httpx.Response(
            200,
            json={
                "user_id": "11" if token in {"first-token", "renewed-token"} else "22",
                "username": "alice"
                if token in {"first-token", "renewed-token", "collision"}
                else "bob",
                "account_type": "BUSINESS",
                "name": "Refreshed" if token == "renewed-token" else "Initial",
            },
        )
    if request.url.path.endswith("/33/comments"):
        return httpx.Response(200, json={"data": [{"id": "44"}]})
    if request.url.path.endswith("/44/replies") and request.url.params.get("after") == "next":
        return httpx.Response(200, json={"data": [{"id": "45", "internal": "omit"}]})
    if request.url.path.endswith("/44/replies") and json.loads(request.content) == {
        "message": "hello"
    }:
        return httpx.Response(200, json={"id": "45"})
    if request.method in {"POST", "DELETE"} and request.url.path.endswith(("/44", "/33")):
        return httpx.Response(200, json={"success": True})
    if request.url.path.endswith("/11/messages"):
        body = json.loads(request.content)
        assert body["recipient"] == {"id": "55"}
        if body.get("sender_action") == "mark_seen":
            return httpx.Response(200, json={"success": True})
        if body["message"].get("text") == "timeout":
            msg = "lost"
            raise httpx.ReadError(msg)
        return httpx.Response(200, json={"message_id": "66"})
    if request.method == "POST" or request.url.path.endswith("/77"):
        return await post(request)
    return other(request)


patch.object(httpx.AsyncHTTPTransport, "handle_async_request", graph).start()


def other(request: httpx.Request) -> httpx.Response:
    if request.url.host == "example.cdninstagram.com":
        if not (root / "second_attempt").exists():
            (root / "second_attempt").touch()
            return httpx.Response(503)
        return httpx.Response(200, content=b"test photo")
    return media(request)


def media(request: httpx.Request) -> httpx.Response:
    path = request.url.path.split("/", 2)[-1]
    query = request.url.params
    if path == "me/conversations" and query.get("platform") == "instagram":
        return httpx.Response(200, json={"data": [{"id": "t_42"}]})
    if path == "t_42/messages":
        return httpx.Response(200, json={"data": [{"message": "private message"}]})
    if path == "11/insights" and query.get("metric") == "reach":
        return httpx.Response(200, json={"data": [{"name": "reach", "values": [{"value": 0}]}]})
    if path == "33/insights" and query.get("metric") == "views":
        return httpx.Response(200, json={"data": []})
    if path == "55" and "follower_count" in query["fields"]:
        return httpx.Response(200, json={"username": "visitor", "follower_count": 3})
    if path == "35":
        return httpx.Response(
            200,
            json={
                "children": {
                    "data": [{"media_url": "https://example.cdninstagram.com/image"}],
                    "paging": {"next": "private"},
                }
            },
        )
    if path == "11/stories":
        return httpx.Response(200, json={"data": []})
    if path in ("429", "503", "403"):
        return httpx.Response(int(path))
    if path == "11/media" and query.get("limit") == "20":
        if query.get("after") == "next":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(
            200,
            json={
                "data": [{"id": "33"}],
                "paging": {"next": "private", "cursors": {"after": "next"}},
            },
        )
    if path == "34":
        return httpx.Response(200, json={"id": "34"})
    if path == "33":
        return httpx.Response(
            200,
            json={
                "id": "33",
                "media_url": "https://example.cdninstagram.com/image",
                "media_type": "IMAGE",
            },
        )
    return httpx.Response(400, json={"error": {"code": 100}})


async def post(request: httpx.Request) -> httpx.Response:

    if request.url.path.endswith("/77"):
        return httpx.Response(
            200, json={"status_code": "PUBLISHED" if (root / "checked").exists() else "FINISHED"}
        )
    body = json.loads(request.content)
    if request.url.path.endswith("/media_publish"):
        with (root / "writes").open("a") as log:
            log.write("publish\n")
        if (root / "disconnect").exists():
            if (root / "published").exists():
                (root / "checked").touch()
            msg = "lost response"
            raise httpx.ReadTimeout(msg)
        return httpx.Response(200, json={"id": "88"})
    if (root / "origin").exists():
        assert body["image_url"].startswith("https://example.trycloudflare.com/")
        async with aiohttp.ClientSession() as session:
            origin = (root / "origin").read_text().strip()
            async with session.get(
                body["image_url"].replace("https://example.trycloudflare.com", origin)
            ) as res:
                assert await res.read() == (root / "photo.jpg").read_bytes()
        return httpx.Response(200, json={"id": "77"})
    port = json.loads((root / "config.json").read_text())["port"]
    async with aiohttp.ClientSession() as session:
        base = f"http://127.0.0.1:{port}"
        async with session.get(base + "/config.json") as res:
            assert res.status == 404
        for key in ("image_url", "video_url", "cover_url"):
            if key in body:
                if (root / "advance").exists():
                    patch.object(time, "time", return_value=time.time() + 601).start()
                    async with session.get(
                        body[key].replace("https://test.invalid", base)
                    ) as expired:
                        if expired.status != 404:
                            return httpx.Response(400)
                        msg = "lost"
                        raise httpx.ReadTimeout(msg)
                async with session.get(body[key].replace("https://test.invalid", base)) as res:
                    assert (
                        await res.read()
                        == (root / ("test.mp4" if key == "video_url" else "photo.jpg")).read_bytes()
                    )
    return httpx.Response(200, json={"id": "77"})


async def unified(request: httpx.Request, token: str) -> httpx.Response:
    assert request.url.host == "graph.facebook.com"
    assert "access_token" not in request.url.params
    path = request.url.path.removeprefix("/v27.0/")
    with (root / "unified-requests").open("a") as log:
        log.write(f"{request.method} {path}\n")
    if token == "unified-bad":
        return httpx.Response(
            401, json={"error": {"code": 190, "error_subcode": 463, "message": token}}
        )
    if path == "me/assigned_instagram_accounts":
        if token == "unified-empty":
            return httpx.Response(200, json={"data": []})
        if token == "unified-single" or request.url.params.get("after") == "next":
            return httpx.Response(200, json={"data": [{"id": "99", "username": "carol"}]})
        return httpx.Response(
            200,
            json={
                "data": [{"id": "88", "username": "dev"}],
                "paging": {"next": "https://untrusted.invalid/", "cursors": {"after": "next"}},
            },
        )
    if path in {"54", "24", "25"}:
        return unified_object(path, request)
    if path == "99":
        assert "account_type" not in request.url.params["fields"]
        return httpx.Response(
            200, json={"id": "999" if token == "unified-wrong" else "99", "username": "carol"}
        )
    if path == "99/media" and request.method == "GET":
        return httpx.Response(200, json={"data": []})
    if path == "99/content_publishing_limit":
        if (root / "deny-publishing").exists():
            return httpx.Response(403, json={"error": {"code": 200}})
        return httpx.Response(200, json={"data": [{"quota_usage": 0}]})
    if path == "me/permissions" and (root / "grants").exists():
        return httpx.Response(
            200, json={"data": [{"permission": "instagram_manage_insights", "status": "granted"}]}
        )
    if path in {"99/media", "99/media_publish", "77"}:
        return await post(request)
    if path == "99/conversations":
        return httpx.Response(200, json={"data": []})
    return httpx.Response(400, json={"error": {"code": 100}})


def unified_object(path: str, request: httpx.Request) -> httpx.Response:
    if path == "54" and request.method == "GET":
        return httpx.Response(200, json={"media": {"id": "24"}})
    if path in {"24", "25"} and request.url.params.get("fields") == "owner":
        return httpx.Response(200, json={"owner": {"id": "88" if path == "24" else "99"}})
    if path == "25":
        return httpx.Response(200, json={"id": "25"})
    return httpx.Response(400)
