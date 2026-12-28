"""Short-lived public access to explicitly staged files."""

import asyncio
import contextlib
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from aiohttp import web

from instagram_mcp.config import Settings
from instagram_mcp.graph import Error

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def valid_origin(value: str) -> bool:
    """Only use configured HTTPS origins without credentials."""
    url = urlsplit(value)
    return bool(
        url.scheme == "https"
        and url.hostname
        and url.username is None
        and not url.query
        and not url.fragment
    )


async def tunnel_url(stream: asyncio.StreamReader | None) -> str:
    """Wait for an actual tunnel connection before sending a link to Meta."""
    if stream is None:
        msg = "Tunnel diagnostics unavailable."
        raise Error(msg)
    origin = None
    async with asyncio.timeout(40):
        async for line in stream:
            match = re.search(rb"https://[a-zA-Z0-9-]+\.trycloudflare\.com\b", line)
            if match:
                origin = match[0].decode()
            if origin and b"Registered tunnel connection" in line:
                return origin
    msg = "Tunnel did not connect."
    raise Error(msg)


@contextlib.asynccontextmanager
async def endpoint(port: int, public_url: str | None) -> AsyncIterator[str]:
    """Use a supplied HTTPS origin or run one temporary Quick Tunnel."""
    if public_url:
        if not valid_origin(public_url):
            msg = "Configure an HTTPS public_url without credentials or query."
            raise Error(msg)
        yield public_url.rstrip("/")
        return
    executable = shutil.which("cloudflared")
    if not executable:
        msg = "Install cloudflared or configure public_url and port."
        raise Error(msg)
    process = await asyncio.create_subprocess_exec(
        executable,
        "tunnel",
        "--no-autoupdate",
        "--url",
        f"http://127.0.0.1:{port}",
        stderr=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        yield await tunnel_url(process.stderr)
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.communicate(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()


def stage(directory: str, paths: list[Path]) -> dict[str, Path]:
    """Pin a private snapshot so the original cannot be swapped during download."""
    assets = {}
    for path in paths:
        key = secrets.token_urlsafe(32) + path.suffix.lower()
        dest = Path(directory) / key
        shutil.copyfile(path, dest)
        assets[key] = dest
    return assets


@contextlib.asynccontextmanager
async def expose(paths: list[Path]) -> AsyncIterator[list[str]]:
    """Limit access to one transfer and support ranged video downloads."""
    settings = Settings.load()
    with tempfile.TemporaryDirectory() as directory:
        assets = await asyncio.to_thread(stage, directory, paths)
        expires = time.time() + 600

        async def serve(request: web.Request) -> web.FileResponse:
            path = assets.get(request.match_info["key"])
            if path is None or time.time() >= expires:
                raise web.HTTPNotFound
            return web.FileResponse(
                path,
                headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
            )

        app = web.Application()
        app.router.add_get("/{key}", serve)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", settings.port if settings.public_url else 0)
            await site.start()
            port = runner.addresses[0][1]
            async with endpoint(port, settings.public_url) as base:
                yield [f"{base}/{key}" for key in assets]
        except TimeoutError:
            msg = "Media transfer timed out. Check Instagram before retrying."
            raise Error(msg) from None
        finally:
            await runner.cleanup()
