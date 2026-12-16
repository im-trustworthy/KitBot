from pathlib import Path

import pytest
import yaml

from kitbot.app import build_bot, main
from kitbot.config import ConfigError, defaults, load_config, platform_status

ROOT = Path(__file__).parents[1]


def keys(tree: dict, prefix: str = "") -> set[str]:
    out = set()
    for key, value in tree.items():
        path = f"{prefix}{key}"
        out.add(path)
        if isinstance(value, dict) and value:
            out |= keys(value, path + ".")
    return out


def test_example_config_matches_defaults():
    example = yaml.safe_load((ROOT / "config.example.yaml").read_text())
    unknown = keys(example) - keys(defaults())
    assert not unknown, f"config.example.yaml has keys the code does not know: {unknown}"


def test_defaults_load_without_a_config_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = load_config(environ={})
    assert config["provider"]["kind"] == "xai"
    assert config["provider"]["model"]
    assert config["limits"]["allowed_chats"] == []


def test_config_file_and_env_overrides(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump(
            {
                "provider": {"model": "from-file"},
                "limits": {"daily_spend_usd": 5},
                "features": {"images": False},
            }
        )
    )
    config = load_config(
        environ={
            "KITBOT_ALLOWED_CHATS": "telegram:-1, discord:2",
            "KITBOT_DAILY_SPEND_USD": "0.5",
            "KITBOT_WEB_SEARCH": "false",
            "PORT": "10000",
        }
    )
    assert config["provider"]["model"] == "from-file"
    assert config["provider"]["image_model"]
    assert config["features"]["images"] is False
    assert config["features"]["web_search"] is False
    assert config["limits"]["daily_spend_usd"] == 0.5
    assert config["limits"]["allowed_chats"] == ["telegram:-1", "discord:2"]
    assert config["platforms"]["groupme"]["port"] == 10000


def test_persona_path_is_relative_to_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "conf"
    folder.mkdir()
    (folder / "p.yaml").write_text("name: Pip\nsystem_prompt: Be Pip.\n")
    (folder / "config.yaml").write_text("persona: p.yaml\n")
    config = load_config(str(folder / "config.yaml"), environ={})
    assert config["persona"] == str(folder / "p.yaml")


@pytest.mark.parametrize(
    "env, error",
    [
        ({"KITBOT_WEB_SEARCH": "maybe"}, "KITBOT_WEB_SEARCH"),
        ({"KITBOT_DAILY_SPEND_USD": "lots"}, "KITBOT_DAILY_SPEND_USD"),
        ({"KITBOT_PROVIDER": "other"}, "provider.kind"),
    ],
)
def test_bad_values(tmp_path, monkeypatch, env, error):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError, match=error):
        load_config(environ=env)


def test_unknown_platform(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("platforms:\n  instagram: {enabled: true}\n")
    with pytest.raises(ConfigError, match="instagram"):
        load_config(environ={})


def test_platform_status(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = load_config(environ={})
    env = {"TELEGRAM_BOT_TOKEN": "t", "SLACK_BOT_TOKEN": "b", "GROUPME_CALLBACK_SECRET": "s" * 20}
    status = platform_status(config, env)
    assert status == {"telegram": "on", "discord": "off", "slack": "off", "groupme": "off"}
    env["GROUPME_BOT_ID"] = "bot"
    assert platform_status(config, env)["groupme"] == "on"
    config["platforms"]["discord"]["enabled"] = True
    assert platform_status(config, env)["discord"] == "missing DISCORD_BOT_TOKEN"
    config["platforms"]["telegram"]["enabled"] = False
    assert platform_status(config, env)["telegram"] == "off"


def test_build_bot_from_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "k")
    config = load_config(environ={"KITBOT_ALLOWED_CHATS": "*", "KITBOT_MUSIC_LINKS": "true"})
    bot = build_bot(config)
    assert bot.persona.name == "Kit"
    assert bot.limits.allow_all
    assert [m.name for m in bot.modules] == ["music_links"]


def test_main_without_tokens_explains_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "k")
    for var in (
        "TELEGRAM_BOT_TOKEN",
        "DISCORD_BOT_TOKEN",
        "SLACK_BOT_TOKEN",
        "SLACK_APP_TOKEN",
        "GROUPME_CALLBACK_SECRET",
        "GROUPME_BOT_ID",
    ):
        monkeypatch.delenv(var, raising=False)
    assert main([]) == 2
    assert "kitbot console" in capsys.readouterr().err


def test_main_without_api_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    assert main([]) == 2
    assert "XAI_API_KEY" in capsys.readouterr().err


def test_main_rejects_short_groupme_secret(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "k")
    monkeypatch.setenv("GROUPME_CALLBACK_SECRET", "short")
    monkeypatch.setenv("GROUPME_BOT_ID", "b")
    assert main(["run", "--only", "groupme"]) == 2
    assert "GROUPME_CALLBACK_SECRET" in capsys.readouterr().err


def test_check_command(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XAI_API_KEY", "super-secret-value")
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "XAI_API_KEY is set" in out
    assert "super-secret-value" not in out


def test_adapter_errors_never_show_secrets(monkeypatch):
    from kitbot.app import describe

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:very-secret-token")
    text = describe(
        RuntimeError("The token `123456:very-secret-token` was rejected by the server.")
    )
    assert "very-secret" not in text
    assert "<TELEGRAM_BOT_TOKEN>" in text
    assert "check the token" in text
