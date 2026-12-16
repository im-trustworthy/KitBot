# Kit

**Give your group chat its own AI. One bot, any chat app, your persona, your keys.**

Kit is a self-hosted AI bot you add to a group chat. Say its name or @mention it, and it answers
in a persona you write. It can search the web and X, make images, and remember the last few
exchanges. One process can serve Telegram, Discord, Slack and GroupMe at the same time. You bring
your own API key; nothing runs on anyone else's server.

```
Sam:  kit, settle this: is a hot dog a sandwich?
Kit:  Structurally, yes: filling in sliced bread. Spiritually, it's its own thing.
Alex: kit image a pigeon wearing a tiny crown
Kit:  [image]
```

## What it does

- **Answers when called.** Start a message with its name (`kit, ...`, `hey kit ...`), end with
  it (`..., kit?`), @mention it, or reply to it. Everything else is ignored.
- **Searches** the web and X when a question needs fresh facts (xAI), and lists its sources.
- **Makes images:** `kit image a cat in a spacesuit`.
- **Remembers** the last few exchanges in each chat, so follow-up questions work.
  `kit forget` clears it.
- **Runs anywhere:** Telegram, Discord and Slack need no public URL. GroupMe needs one.
- **Personas are plain YAML.** Name, trigger words, voice, temperature, maximum reply length.
- **Optional music links:** when someone shares a Spotify, Apple Music, YouTube Music, Deezer,
  Tidal or SoundCloud link, Kit replies with a [song.link](https://song.link) page that has the
  same song on every service.

## Privacy and cost guardrails

- **Only messages that trigger the bot leave the chat.** Kit ignores every other message: it is
  not sent to the model, stored, or logged. Some platforms (GroupMe, Telegram with privacy mode
  off, Slack and Discord when reading channel messages) deliver every message to your bot
  process; Kit drops the ones not meant for it.
- **No message content in logs** unless you turn on `log_content` for debugging.
- **Chat allowlist.** Kit only answers in chats you list, so a stranger can't add your bot to
  their group and spend your API credits.
- **Spend cap.** A per-user rate limit and a daily cost ceiling (default $2/day). When the cap is
  hit, Kit says it's out of juice until midnight UTC.
- **Keys stay in `.env`** on your machine or host.

## Quickstart: Telegram in five minutes

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), an
[xAI API key](https://console.x.ai), and a Telegram account.

1. **Get the code.**

   ```bash
   git clone https://github.com/im-trustworthy/KitBot.git
   cd KitBot
   cp .env.example .env
   ```

2. **Create the Telegram bot.** In Telegram, message [@BotFather](https://t.me/BotFather):
   - send `/newbot`, pick a name and a username, and copy the token it gives you;
   - send `/setprivacy`, pick your bot, and choose **Disable**, so the bot can hear its name in
     groups. (Kit still ignores everything that doesn't call it.)

3. **Paste your keys** into `.env`:

   ```
   XAI_API_KEY=xai-...
   TELEGRAM_BOT_TOKEN=123456:ABC...
   ```

4. **Start it.**

   ```bash
   uv run kitbot
   ```

5. **Add the bot to your group** and say `kit hello`. The first time, Kit answers with the
   chat's ID, such as `telegram:-1001234567890`. Put it in `.env`, then stop Kit (Ctrl+C) and
   start it again:

   ```
   KITBOT_ALLOWED_CHATS=telegram:-1001234567890
   ```

Now try `kit, what's the weather in Lima?` or `kit image a lighthouse at dawn`.

To try Kit without any chat app, run `uv run kitbot console`.

## Other platforms

Each guide covers creating the bot, the tokens to put in `.env`, and the platform's quirks.

| Platform | Connection | Public URL needed | Guide |
| --- | --- | --- | --- |
| Telegram | Bot API, long polling | No | [docs/platforms/telegram.md](docs/platforms/telegram.md) |
| Discord | Gateway | No | [docs/platforms/discord.md](docs/platforms/discord.md) |
| Slack | Socket Mode | No | [docs/platforms/slack.md](docs/platforms/slack.md) |
| GroupMe | Callback URL | Yes | [docs/platforms/groupme.md](docs/platforms/groupme.md) |

Put the tokens for several platforms in `.env` and one `uv run kitbot` serves them all.
`uv run kitbot check` shows which platforms will start, without printing any secret.

**Instagram is not supported.** Meta's Instagram Messaging API only covers one-to-one
conversations, not group chats.

## Talking to Kit

| You say | Kit does |
| --- | --- |
| `kit, <question>` or `hey kit <question>` | Answers |
| `<question>, kit?` | Answers |
| `@kit <question>` or a reply to Kit | Answers |
| `kit image <description>` (also `draw`, `pic`) | Makes an image |
| `kit forget` | Forgets this chat's conversation |
| `kit help` | Shows these commands |
| `/ask`, `/image`, `/forget`, `/help` | The same, as slash commands |

A plain mention of the word mid-sentence, as in "I bought a drum kit", doesn't trigger it.
Set `trigger_anywhere: true` in a persona if you want it to.

## Personas

A persona is a YAML file:

```yaml
name: Quizzy
trigger_words: [quiz, quizzy]
temperature: 0.8
max_reply_chars: 600
system_prompt: |
  You are Quizzy, an upbeat trivia host for a group chat. ...
```

Built-ins: `default` (Kit), `examples/trivia-host` and `examples/roast-master`. To write your
own, copy [src/kitbot/personas/default.yaml](src/kitbot/personas/default.yaml), edit it, and set
`persona: my-persona.yaml` in `config.yaml` (or `KITBOT_PERSONA=my-persona.yaml` in `.env`).

Please don't write personas that impersonate real people.

## Configuration

Everything works with only `.env`. To change more, copy
[config.example.yaml](config.example.yaml) to `config.yaml`; every key is optional and
documented there. The main settings:

- **Model.** `provider.model` and `provider.image_model`. Model IDs change often, so check
  [xAI's docs](https://docs.x.ai) for current ones.
- **Other providers.** Set `provider.kind: openai_compat` and `provider.base_url` to use OpenAI,
  OpenRouter, or a local model served by Ollama or LM Studio. Set `provider.api_key_env` to the
  `.env` variable holding its key. Web and X search are xAI-only.
- **Search.** `features.web_search` and `features.x_search` turn each search on or off.
- **Memory.** `features.memory_turns` sets how many exchanges Kit remembers per chat; 0 turns
  memory off. Memory lives in RAM unless you set `features.memory_path` to a SQLite file.
- **Limits.** `limits.user_requests`, `limits.per_seconds` and `limits.daily_spend_usd`.
- **Music links.** `features.music_links: true`.

Environment variables in `.env` override `config.yaml`; see [.env.example](.env.example).

### What it costs

xAI bills per token, per search call and per image, and reports the cost of every request. Kit
adds those costs up against the daily cap. A short answer costs a fraction of a cent, a
searched answer a little more, and an image a few cents. See [xAI's pricing](https://docs.x.ai)
for current rates. The spend total lives in memory, so it restarts at zero if Kit restarts.

## Hosting

Telegram, Discord and Slack only need a machine that stays on: a home server, a Raspberry Pi,
or any small VPS. GroupMe also needs a public HTTPS URL.

**Docker:**

```bash
docker build -t kitbot .
docker run --env-file .env -p 8080:8080 kitbot
```

**Render:** [render.yaml](render.yaml) is a Blueprint for a Docker web service with a health
check at `/healthz`. In the Render dashboard, choose **New > Blueprint**, pick your fork, and
fill in the environment variables it asks for.

## Development

```bash
uv sync                  # install, including dev tools
uv run pytest            # tests (no network, no API key needed)
uv run ruff check .      # lint
uv run ruff format .     # format
uv run kitbot console    # try it in the terminal
```

[AGENTS.md](AGENTS.md) describes the layout and the rules a change must keep. Adding a platform
means one adapter file in `src/kitbot/adapters/` plus a guide in `docs/platforms/`.

## License

[MIT](LICENSE)
