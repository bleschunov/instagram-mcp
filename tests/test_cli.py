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


def test_unified_select(env: dict[str, str], tmp_path: Path) -> None:
    token = "unified-shared"
    args = ("add", "--provider", "unified")
    assert "carol" in cli(env, "discover", token=token)
    assert "--account" in cli(env, *args, token=token)
    assert "--account" in cli(env, *args, "--account", "wrong", token=token)
    assert "different account ID" in cli(env, *args, "--account", "carol", token="unified-wrong")
    assert "No assigned" in cli(env, *args, token="unified-empty")
    assert "subcode 463" in cli(env, *args, token="unified-bad")
    assert not (tmp_path / "config.json").exists()
    assert not list(tmp_path.glob("*.secret"))
    assert "carol" in cli(env, *args, "--account", "@Carol", token=token)
    assert token not in (tmp_path / "config.json").read_text()
    assert cli(env, "list").strip() == "carol"
    assert "provider=unified" in cli(env, "doctor", "carol")
    assert "publishing=ok quota_usage=0" in cli(env, "doctor")
    assert "unsupported" in cli(env, "refresh", "carol")
    (tmp_path / "deny-publishing").touch()
    assert "publishing=unverified" in cli(env, "doctor", "carol")
    assert all(
        line.startswith("GET ") for line in (tmp_path / "unified-requests").read_text().splitlines()
    )
    cli(env, "remove", "carol")
    assert not list(tmp_path.glob("*.secret"))


def test_legacy_config(env: dict[str, str], tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text('{"accounts":{"alice":"11"},"default":"alice"}')
    (tmp_path / "bleschunov-instagram-mcp-11.secret").write_text("first-token")
    assert "carol" in cli(env, "add", "--provider", "unified", token="unified-single")
    assert "Refreshed alice" in cli(env, "refresh", "alice")
    assert "* alice" in cli(env, "list")
    assert "does not match" in cli(env, "add", "--account", "carol", token="first-token")
