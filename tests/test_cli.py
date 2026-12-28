import os
import subprocess
import sys
from pathlib import Path

CLI = os.environ.get("INSTAGRAM_TEST_CLI", str(Path(sys.executable).with_name("instagram-mcp")))


def test_help() -> None:
    result = subprocess.run([CLI, "--help"], capture_output=True, text=True, check=False, timeout=5)
    assert result.returncode == 0
    assert "account" in result.stdout


def cli(env: dict[str, str], *args: str, token: str = "") -> str:
    result = subprocess.run(
        [CLI, "account", *args],
        input=token + "\n",
        text=True,
        capture_output=True,
        env=env,
        check=False,
        timeout=10,
    )
    output = result.stdout + result.stderr
    if token:
        assert token not in output
    return output


def test_account(env: dict[str, str], tmp_path: Path) -> None:
    assert "alice" in cli(env, "add", token="first-token")
    assert "first-token" not in next(tmp_path.glob("*.json")).read_text()
    assert "expired" in cli(env, "add", token="rejected-token")


def test_manage(env: dict[str, str]) -> None:
    cli(env, "add", token="first-token")
    cli(env, "add", token="second-token")
    assert "alice" in cli(env, "default", "alice")
    assert "* alice" in cli(env, "list")
    assert "Unknown" in cli(env, "remove", "unknown")
    cli(env, "remove", "alice")
    assert cli(env, "list").strip() == "bob"


def test_refresh(env: dict[str, str]) -> None:
    cli(env, "add", token="first-token")
    assert "Refreshed alice" in cli(env, "refresh", "alice")


def test_reassigned_username(env: dict[str, str]) -> None:
    cli(env, "add", token="first-token")
    cli(env, "default", "alice")
    assert "different" in cli(env, "add", token="collision")
    assert "* alice" in cli(env, "list")
    assert "Refreshed alice" in cli(env, "refresh", "alice")
