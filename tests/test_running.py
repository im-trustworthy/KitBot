"""Knowing when a Kit is already answering from this folder, so a second copy doesn't answer
every message twice. Uses real file locks and a real second process; nothing leaves the
machine."""

import json
import os
import subprocess
import sys
import textwrap

import httpx
import pytest

from kitbot import running
from kitbot.app import main
from kitbot.dashboard.server import Dashboard, create_app

from .test_dashboard import PORT, home, keep_environment  # noqa: F401
from .test_mcp import call, connect, refused

pytestmark = pytest.mark.skipif(running.fcntl is None, reason="copies aren't tracked on Windows")

HOLDER = textwrap.dedent(
    """
    import sys, time
    from kitbot import running
    claim, taken = running.claim(sys.argv[1].split(","))
    print("taken" if taken else "ready", flush=True)
    time.sleep(60)
    """
)


@pytest.fixture
def holder(home):  # noqa: F811
    """Another Kit, in its own process, answering on the given chat apps from this folder."""
    started = []

    def start(platforms: str = "discord") -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, "-c", HOLDER, platforms],
            cwd=home,
            stdout=subprocess.PIPE,
            text=True,
        )
        started.append(proc)
        assert proc.stdout.readline().strip() == "ready"
        return proc

    yield start
    for proc in started:
        proc.kill()
        proc.wait()


def test_a_claim_shows_while_held_and_goes_when_released(home):  # noqa: F811
    claim, taken = running.claim(["discord", "telegram"])
    assert taken == []
    copies = running.running()
    assert [c.platform for c in copies] == ["discord", "telegram"]
    assert {c.pid for c in copies} == {os.getpid()}
    assert all(c.since for c in copies)
    claim.release()
    assert running.running() == []


def test_a_second_copy_gets_nothing(home):  # noqa: F811
    first, _ = running.claim(["discord"])
    second, taken = running.claim(["telegram", "discord"])
    assert [c.platform for c in taken] == ["discord"]
    assert taken[0].pid == os.getpid()
    # The free chat app isn't left locked by the copy that was turned away.
    assert [c.platform for c in running.running()] == ["discord"]
    first.release()
    second.release()


def test_different_chat_apps_can_run_side_by_side(home):  # noqa: F811
    one, taken_one = running.claim(["discord"])
    two, taken_two = running.claim(["telegram"])
    assert taken_one == taken_two == []
    one.release()
    two.release()


def test_a_folder_that_cant_be_written_is_skipped(tmp_path):
    claim, taken = running.claim(["discord"], folder=tmp_path / "missing" / "folder")
    assert taken == [] and claim.files == []


def test_another_process_is_seen_and_can_be_stopped(holder):
    proc = holder("discord,slack")
    copies = running.running()
    assert {c.platform for c in copies} == {"discord", "slack"}
    assert {c.pid for c in copies} == {proc.pid}

    import asyncio

    left = asyncio.run(running.stop(copies))
    assert left == []
    assert proc.wait(timeout=5) != 0
    assert running.running() == []


def test_run_refuses_a_chat_app_already_answered(holder, capsys):
    proc = holder("discord")
    assert main(["run"]) == 2
    err = capsys.readouterr().err
    assert f"already answering on discord (process {proc.pid}" in err
    assert "two answers" in err


def test_check_says_what_is_running(holder, capsys):
    proc = holder("discord")
    assert main(["check"]) == 0
    assert f"running:   discord (process {proc.pid}, since" in capsys.readouterr().out


async def test_the_dashboard_sees_an_outside_copy_and_wont_start_another(holder):
    proc = holder("discord")
    dash = Dashboard(port=PORT)
    transport = httpx.ASGITransport(app=create_app(dash))
    async with httpx.AsyncClient(
        transport=transport,
        base_url=f"http://127.0.0.1:{PORT}",
        headers={"X-Kit-Token": dash.token},
    ) as c:
        state = (await c.get("/api/state")).json()
        assert state["bot"]["running"] is False
        assert state["bot"]["outside"] == [
            {
                "chat_app": "discord",
                "process": proc.pid,
                "since": state["bot"]["outside"][0]["since"],
            }
        ]
        response = await c.post("/api/bot/start")
        assert response.status_code == 400
        assert "already running outside the dashboard" in response.json()["error"]
        assert (await c.get("/api/bot/log")).json()["outside"][0]["chat_app"] == "discord"
    assert not dash.runner.running


async def test_mcp_status_counts_a_copy_started_in_a_terminal(holder):
    proc = holder("discord")
    async with connect() as kit:
        status = await call(kit, "get_status")
        assert status["bot_running"] is True
        assert status["bot_started_by"].startswith("outside these tools")
        assert status["running_outside"][0]["process"] == proc.pid
        assert status["bot_since"]

        assert "already running outside these tools" in await refused(kit, "start_bot")
        assert "can't restart it" in await refused(kit, "restart_bot")
        changed = await call(kit, "set_name", name="Biscuit")
        assert "restart" in changed["needs_restart"]
        log = await call(kit, "bot_log")
        assert "outside these tools" in log["note"]

        # Left alone unless asked.
        assert (await call(kit, "stop_bot"))["bot_running"] is True
        assert proc.poll() is None

        stopped = await call(kit, "stop_bot", include_outside=True)
        assert stopped["bot_running"] is False
        assert stopped["stopped_outside"][0]["chat_app"] == "discord"
        assert proc.wait(timeout=5) != 0
        assert "needs_restart" not in await call(kit, "set_name", name="Pip")


def test_the_lock_folder_stays_out_of_git_and_images():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".gitignore")) as f:
        assert ".kitbot/" in f.read().split()
    with open(os.path.join(root, ".dockerignore")) as f:
        assert ".kitbot" in f.read().split()
    assert json.dumps(running.Copy("discord", 1, None).as_dict()) == (
        '{"chat_app": "discord", "process": 1, "since": null}'
    )
