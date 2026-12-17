"""The local dashboard and shipping settings to a host. Offline: Render is mocked."""

import json
import os

import httpx
import pytest
import yaml

from kitbot import hosting
from kitbot.config import load_config, parse_settings
from kitbot.dashboard.server import Dashboard, create_app
from kitbot.envfile import read_env

PORT = 8765


@pytest.fixture(autouse=True)
def keep_environment():
    """Saving keys also sets them in this process, as it must; put the environment back."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A folder with a .env, as the dashboard would find it."""
    monkeypatch.chdir(tmp_path)
    for name in ("KITBOT_NAME", "KITBOT_ALLOWED_CHATS", "PORT", "RENDER_API_KEY", "RENDER_SERVICE"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("XAI_API_KEY=test-key\nKITBOT_NAME=Wren\n")
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setenv("KITBOT_NAME", "Wren")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "discord-test-token")
    return tmp_path


@pytest.fixture
def dash(home):
    return Dashboard(port=PORT)


@pytest.fixture
async def client(dash):
    transport = httpx.ASGITransport(app=create_app(dash))
    async with httpx.AsyncClient(
        transport=transport,
        base_url=f"http://127.0.0.1:{PORT}",
        headers={"X-Kit-Token": dash.token},
    ) as c:
        yield c


async def test_api_needs_the_token(dash):
    transport = httpx.ASGITransport(app=create_app(dash))
    async with httpx.AsyncClient(transport=transport, base_url=f"http://127.0.0.1:{PORT}") as c:
        assert (await c.get("/")).status_code == 200
        assert (await c.get("/api/state")).status_code == 401
        wrong = await c.get("/api/state", headers={"X-Kit-Token": "guess"})
        assert wrong.status_code == 401


async def test_other_hosts_are_refused(dash):
    transport = httpx.ASGITransport(app=create_app(dash))
    async with httpx.AsyncClient(transport=transport, base_url="http://evil.example") as c:
        response = await c.get("/api/state", headers={"X-Kit-Token": dash.token})
    assert response.status_code == 403


async def test_state_shows_settings_but_never_secrets(client):
    state = (await client.get("/api/state")).json()
    assert state["settings"]["name"] == "Wren"
    assert "{name}" in state["settings"]["personality"]["system_prompt"]
    assert state["secrets"]["XAI_API_KEY"] is True
    assert state["secrets"]["TELEGRAM_BOT_TOKEN"] is False
    assert "test-key" not in json.dumps(state)
    assert "discord-test-token" not in json.dumps(state)


async def test_save_writes_only_changes_and_keeps_env_settings_in_env(client, home):
    settings = (await client.get("/api/state")).json()["settings"]
    settings["personality"]["temperature"] = 0.4
    settings["personality"]["system_prompt"] += "\nNever use emojis."
    settings["features"]["videos"] = True
    settings["name"] = "Pip"
    response = await client.post("/api/settings", json={"settings": settings})
    assert response.status_code == 200, response.text

    saved = yaml.safe_load((home / "config.yaml").read_text())
    assert saved["personality"]["temperature"] == 0.4
    assert saved["personality"]["system_prompt"].endswith("Never use emojis.")
    assert saved["features"] == {"videos": True}
    assert "provider" not in saved and "name" not in saved
    assert read_env(home / ".env")["KITBOT_NAME"] == "Pip"

    config = load_config()
    assert config["name"] == "Pip" and config["features"]["videos"] is True


async def test_bad_settings_are_refused_and_nothing_is_written(client, home):
    settings = (await client.get("/api/state")).json()["settings"]
    settings["personality"]["top_p"] = 3
    response = await client.post("/api/settings", json={"settings": settings})
    assert response.status_code == 400 and "top_p" in response.json()["error"]
    assert not (home / "config.yaml").exists()


async def test_secrets_are_written_to_env_and_never_echoed(client, home):
    response = await client.post(
        "/api/secrets", json={"values": {"TELEGRAM_BOT_TOKEN": "123:abc", "XAI_API_KEY": ""}}
    )
    body = response.json()
    assert body["saved"] == ["TELEGRAM_BOT_TOKEN"] and body["secrets"]["TELEGRAM_BOT_TOKEN"]
    assert "123:abc" not in response.text
    env = read_env(home / ".env")
    assert env["TELEGRAM_BOT_TOKEN"] == "123:abc" and env["XAI_API_KEY"] == "test-key"


async def test_unknown_secret_names_are_refused(client):
    response = await client.post("/api/secrets", json={"values": {"PATH": "/tmp"}})
    assert response.status_code == 400


async def test_test_chat_uses_unsaved_settings(client, dash, monkeypatch):
    from .conftest import FakeProvider

    fake = FakeProvider(replies=["sup"])
    monkeypatch.setattr("kitbot.dashboard.server.build_provider", lambda cfg: fake)
    settings = (await client.get("/api/state")).json()["settings"]
    settings["personality"]["system_prompt"] = "You are {name}. Answer in one word."
    response = await client.post("/api/test", json={"settings": settings, "text": "hi"})
    assert response.json()["text"] == "sup"
    assert fake.requests[0].system.startswith("You are Wren. Answer in one word.")


async def test_test_chat_can_send_a_picture(client, monkeypatch):
    from .conftest import FakeProvider

    fake = FakeProvider(replies=["a cat"])
    monkeypatch.setattr("kitbot.dashboard.server.build_provider", lambda cfg: fake)
    settings = (await client.get("/api/state")).json()["settings"]
    picture = "data:image/png;base64,iVBORw0KGgo="
    response = await client.post(
        "/api/test", json={"settings": settings, "text": "what is this?", "picture": picture}
    )
    assert response.json()["text"] == "a cat"
    assert fake.requests[0].images[0].mime_type == "image/png"


async def test_host_env_has_settings_and_secrets(client):
    body = (await client.post("/api/host/env")).json()
    lines = dict(line.split("=", 1) for line in body["block"].splitlines())
    assert lines["XAI_API_KEY"] == "test-key"
    assert lines["DISCORD_BOT_TOKEN"] == "discord-test-token"
    assert lines["KITBOT_NAME"] == "Wren"
    assert parse_settings(lines["KITBOT_SETTINGS"], "test") == {"name": "Wren"}


# Hosting ------------------------------------------------------------------------------------


def test_portable_settings_fold_in_a_persona_file(home, monkeypatch):
    monkeypatch.delenv("KITBOT_NAME")
    (home / "mine.yaml").write_text(
        "name: Biscuit\ntrigger_words: [biscuit]\ntemperature: 0.2\n"
        "system_prompt: You are {name}, a dog.\n"
    )
    (home / "config.yaml").write_text("persona: mine.yaml\nfeatures:\n  memory_path: kit.db\n")
    settings = hosting.portable_settings(load_config())
    assert settings["name"] == "Biscuit"
    assert settings["personality"]["system_prompt"] == "You are {name}, a dog."
    assert settings["personality"]["temperature"] == 0.2
    assert "persona" not in settings and "features" not in settings


def test_settings_round_trip_through_the_env_var(home):
    (home / "config.yaml").write_text("personality:\n  temperature: 0.3\n")
    env = hosting.host_env()
    elsewhere = load_config(environ={"KITBOT_SETTINGS": env["KITBOT_SETTINGS"]})
    assert elsewhere["personality"]["temperature"] == 0.3


def render_mock(calls, deploy_answers=(201,), statuses=("live",)):
    deploys = list(deploy_answers)
    states = list(statuses)

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        assert req.headers["authorization"] == "Bearer rnd_test"
        if req.method == "GET" and req.url.path == "/v1/services":
            return httpx.Response(
                200,
                json=[
                    {"service": {"id": "srv-other", "name": "kitbot-old"}},
                    {"service": {"id": "srv-1", "name": "kitbot", "dashboardUrl": "https://r/s"}},
                ],
            )
        if req.method == "PUT":
            return httpx.Response(200, json={})
        if req.method == "POST":
            code = deploys.pop(0)
            return httpx.Response(code, json={"id": "dep-1", "status": "created"})
        return httpx.Response(200, json={"status": states.pop(0)})

    return httpx.AsyncClient(
        base_url="https://api.render.test/v1", transport=httpx.MockTransport(handler)
    )


async def test_ship_sets_every_variable_and_redeploys(home, monkeypatch):
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test")
    calls, said = [], []
    code = await hosting.ship_to_render(client=render_mock(calls), say=said.append, wait=True)
    assert code == 0, said
    puts = {
        path.rsplit("/", 1)[-1]: body["value"] for method, path, body in calls if method == "PUT"
    }
    assert set(puts) == {"KITBOT_SETTINGS", "XAI_API_KEY", "DISCORD_BOT_TOKEN", "KITBOT_NAME"}
    assert all("/srv-1/" in path for method, path, _ in calls if method == "PUT")
    deploy = [body for method, path, body in calls if method == "POST"]
    assert deploy == [{"deployMode": "deploy_only"}]
    assert "Live" in said[-1]
    assert not any("test-key" in line for line in said)


async def test_ship_falls_back_to_a_full_build(home, monkeypatch):
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test")
    calls = []
    await hosting.ship_to_render(
        client=render_mock(calls, deploy_answers=(400, 201)), say=lambda _: None, wait=False
    )
    assert [body for method, _, body in calls if method == "POST"] == [
        {"deployMode": "deploy_only"},
        {},
    ]


async def test_ship_explains_a_missing_service(home, monkeypatch):
    monkeypatch.setenv("RENDER_API_KEY", "rnd_test")
    said = []
    code = await hosting.ship_to_render(
        name="nope", client=render_mock([]), say=said.append, wait=False
    )
    assert code == 1 and "No Render service named 'nope'" in said[-1]


async def test_ship_needs_a_render_key(home):
    said = []
    assert await hosting.ship_to_render(say=said.append) == 2
    assert "RENDER_API_KEY" in said[-1]


def test_ship_env_file_for_other_hosts(home, capsys):
    from kitbot.app import main

    assert main(["ship", "--env-file", "kit.env"]) == 0
    written = (home / "kit.env").read_text()
    assert "KITBOT_SETTINGS=" in written and "XAI_API_KEY=test-key" in written
    assert (home / "kit.env").stat().st_mode & 0o077 == 0
    assert "test-key" not in capsys.readouterr().out


def test_a_new_host_stays_up_until_its_settings_arrive(home, monkeypatch):
    from kitbot import app

    monkeypatch.delenv("DISCORD_BOT_TOKEN")
    monkeypatch.setenv("PORT", "8080")
    served = {}

    async def fake_serve(bot, adapters):
        served["platforms"] = [a.platform for a in adapters]
        return 0

    monkeypatch.setattr(app, "serve", fake_serve)
    assert app.main(["run"]) == 0
    assert served["platforms"] == ["health"]


def test_a_settings_file_with_nothing_left_in_it_still_loads(home):
    from kitbot.config import parse_settings

    assert parse_settings("# only a comment\n", "config.yaml") == {}
    assert parse_settings("{}", "config.yaml") == {}
    assert parse_settings("# saved\n{}\n", "config.yaml") == {}
    store = Dashboard(port=PORT).store
    store.save({"name": "Biscuit"})  # the name lives in .env, so config.yaml is left empty
    assert load_config()["name"] == "Biscuit"


def test_picking_another_persona_takes_its_values(home):
    store = Dashboard(port=PORT).store
    draft = store.current()
    draft["persona"] = "examples/trivia-host"
    store.save(draft)
    assert yaml.safe_load((home / "config.yaml").read_text()) == {"persona": "examples/trivia-host"}
    draft = store.current()
    draft["persona"] = "default"
    draft["personality"]["temperature"] = 0.3
    store.save(draft)
    assert yaml.safe_load((home / "config.yaml").read_text()) == {
        "personality": {"temperature": 0.3}
    }
