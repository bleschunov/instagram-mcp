"""Local Instagram command line."""

import asyncio

import typer

from instagram_mcp.config import Settings
from instagram_mcp.graph import Error
from instagram_mcp.log import configure_logging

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
def add() -> None:
    """Connect a professional account with an Instagram Login token."""
    token = typer.prompt("Access token", hide_input=True)
    typer.echo(asyncio.run(Settings.load().add(token)))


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
