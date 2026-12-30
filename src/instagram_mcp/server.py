"""Local MCP server."""

import asyncio
import time

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import ValidationError

from instagram_mcp.config import Settings
from instagram_mcp.graph import Data, Error, Provider
from instagram_mcp.log import event
from instagram_mcp.publish import Carousel, Photo, Reel, Story
from instagram_mcp.social import SOCIAL
from instagram_mcp.tools import TOOLS, Tool
from instagram_mcp.unified import verify_owner

TOOLS.update(SOCIAL)
TOOLS["publish_photo"] = Photo
TOOLS["publish_reel"] = Reel
TOOLS["publish_story"] = Story
TOOLS["publish_carousel"] = Carousel

server = Server("instagram-mcp")


async def catalogue() -> list[types.Tool]:
    """Expose operations implemented for connected accounts."""
    return [
        types.Tool(name=name, description=tool.__doc__, inputSchema=tool.model_json_schema())
        for name, tool in TOOLS.items()
    ]


def rejected(
    message: str, code: str = "operation_failed", **details: object
) -> types.CallToolResult:
    """Report an operation error without an SDK traceback."""
    return types.CallToolResult(
        isError=True,
        structuredContent={"error": {"code": code, "message": message, **details}},
        content=[types.TextContent(type="text", text=message)],
    )


def parse(name: str, arguments: Data) -> Tool:
    """Accept only registered tools."""
    if name not in TOOLS:
        msg = "Unsupported operation."
        raise Error(msg)
    return TOOLS[name].model_validate(arguments)


async def invoke(name: str, arguments: Data) -> Data | types.CallToolResult:
    """Resolve credentials afresh for every command."""
    try:
        command = parse(name, arguments)
        client = await asyncio.to_thread(Settings.load().client, command.account)
        if client.unified:
            await verify_owner(client, arguments)
        return await command.execute(client)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        return rejected(f"Invalid {issue['loc']}: {issue['msg']}", "invalid_input")
    except Error as exc:
        return rejected(str(exc), exc.code, **exc.details)
    except Exception:  # noqa: BLE001 - isolate failures and redact provider details
        event("operation_failed")
        return rejected("Operation failed. Check configuration and keyring availability.")


server.list_tools()(catalogue)  # type: ignore[no-untyped-call]
server.call_tool(validate_input=False)(invoke)


async def renew() -> None:
    """Check due accounts independently on startup and hourly."""
    while True:
        settings = Settings.load()
        for name, uid in settings.accounts.items():
            if settings.provider(uid) == Provider.UNIFIED:
                continue
            if time.time() >= settings.refresh_after.get(uid, 0):
                try:
                    await settings.refresh(name)
                except Error as exc:
                    if exc.code == "token_invalid":
                        event(
                            "token_invalid", account=name, action="Run instagram-mcp account add."
                        )
                    else:
                        event("refresh_failed", account=name)
                except Exception:  # noqa: BLE001 - isolate failures and redact provider details
                    event("refresh_failed")
        await asyncio.sleep(3600)


async def run() -> None:
    """Serve until the client disconnects."""
    async with stdio_server() as (reader, writer), asyncio.TaskGroup() as group:
        worker = group.create_task(renew())
        event("started")
        try:
            await server.run(reader, writer, server.create_initialization_options())
        finally:
            worker.cancel()
            event("stopped")
