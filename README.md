# Kit

**Give your group chat its own AI. One bot, any chat app, your persona, your keys.**

## What Kit is

- **An AI member for your group chat.** Kit is a bot you host yourself and add to a group. Say
  its name (`kit, ...`), @mention it, or reply to it, and it answers in a personality you write
  in a short YAML file.
- **One bot, four chat apps.** One running copy serves Telegram, Discord, Slack and GroupMe at
  the same time. Setup is pasting your keys into one file and running one command.
- **More than chat.** It looks things up on the web and on X for current answers, makes images
  on request (`kit image a lighthouse at dawn`), and remembers the last few exchanges so
  follow-up questions work.
- **Private and cheap by design.** Only messages that call Kit are sent to the AI; everything
  else is ignored and nothing is logged. It works only in chats you approve, with a per-person
  rate limit and a daily spending cap (default $2).
- **Your keys, your rules.** It runs on your computer or a small server with your own xAI key,
  or another AI provider. Swap in a new personality, and turn features on or off, such as
  replying to shared song links with a page listing the song on every music service.

```
Sam:  kit, settle this: is a hot dog a sandwich?
Kit:  Structurally, yes: filling in sliced bread. Spiritually, it's its own thing.
Alex: kit image a pigeon wearing a tiny crown
Kit:  [image]
```

## Set it up

Pick your chat app. Each guide goes from nothing to a working bot, one step at a time, and says
what to expect after each step. They're written so you can follow them yourself or hand them to
an AI coding agent: open this repository in the agent and ask it to *"set up Kit on Telegram
using docs/platforms/telegram.md"*. The agent runs the terminal steps and tells you when it's
your turn to click something.

| Chat app | Time | Public URL needed | Guide |
| --- | --- | --- | --- |
| Telegram | about 5 minutes | No | [docs/platforms/telegram.md](docs/platforms/telegram.md) |
| Discord | about 10 minutes | No | [docs/platforms/discord.md](docs/platforms/discord.md) |
| Slack | about 10 minutes | No | [docs/platforms/slack.md](docs/platforms/slack.md) |
| GroupMe | about 15 minutes | Yes | [docs/platforms/groupme.md](docs/platforms/groupme.md) |

[docs/setup.md](docs/setup.md) covers what every guide shares: what you need, running several
chat apps at once, keeping Kit running, and fixing common problems.

**Instagram is not supported.** Meta's Instagram Messaging API only covers one-to-one
conversations, not group chats.

### The setup wizard

Rather answer questions than edit files? Get the code, then run the wizard:

```bash
git clone https://github.com/im-trustworthy/KitBot.git
cd KitBot
uv run kitbot setup
```

It asks for the bot's name, personality, keys and daily spending cap, and saves each answer to
`.env`. Before it saves a key or token, it checks it with the service that issued it, and warns
about common mistakes, such as Telegram's privacy mode still being on. It never shows a key on
screen. At the end it starts the bot: say hello in your group, and the wizard asks whether to
switch the bot on there. Run it again any time to change something; it keeps whatever already
works. The guides below cover the same ground step by step.

### Quickstart: Telegram in five minutes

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

3. **Paste your keys** into `.env`, filling in the lines that are already there (don't add a
   second `XAI_API_KEY=` line: the last one wins). The xAI account needs credits.

   ```
   XAI_API_KEY=xai-...
   TELEGRAM_BOT_TOKEN=123456:ABC...
   ```

4. **Start it.**

   ```bash
   uv run kitbot
   ```

5. **Add the bot to your group** and say `kit hello`. The first time, Kit answers with the
   chat's ID, such as `telegram:-1001234567890`. Allow it, then stop Kit (Ctrl+C) and start it
   again:

   ```bash
   uv run kitbot allow telegram:-1001234567890
   ```

Now try `kit, what's the weather in Lima?` or `kit image a lighthouse at dawn`.

To try Kit without any chat app, run `uv run kitbot console`.

### Give it your own name

Kit is only the default. Set `KITBOT_NAME` in `.env` and the bot answers to that name instead,
and introduces itself with it:

```
KITBOT_NAME=Jarvis
```

Now people say `jarvis, what's up?`. Restart the bot after changing it. The name people see on
the bot's profile is set in each chat app (BotFather, the Discord or Slack app settings, the
GroupMe bot), so rename it there too.

## Talking to Kit

These examples use the default name; use yours if you set `KITBOT_NAME`.

| You say | Kit does |
| --- | --- |
| `kit, <question>` or `hey kit <question>` | Answers |
| `<question>, kit?` | Answers |
| `@kit <question>` or a reply to Kit | Answers |
| `kit image <description>` (also `draw ...`, `picture of ...`) | Makes an image |
| `kit forget` | Forgets this chat's conversation |
| `kit help` | Shows these commands |
| `/ask`, `/image`, `/forget`, `/help` | The same, as slash commands (not on Slack) |

A plain mention of the word mid-sentence, as in "I bought a drum kit", doesn't trigger it.
Set `trigger_anywhere: true` in a persona if you want it to.

## Privacy and cost guardrails

- **Only messages that trigger the bot leave the chat.** Kit ignores every other message: it is
  not sent to the model, stored, or logged. Some platforms (GroupMe, Telegram with privacy mode
  off, Slack and Discord when reading channel messages) deliver every message to your bot
  process; Kit drops the ones not meant for it.
- **No message content in logs** unless you turn on `log_content` for debugging.
- **Chat allowlist.** Kit only answers in chats you list, so a stranger can't add your bot to
  their group and spend your API credits.
- **Spend cap.** A per-user rate limit and a daily cost ceiling (default $2/day). When the cap is
  hit, Kit says it's out of juice until midnight UTC. It protects you from a group that won't
  stop asking for images; set `KITBOT_DAILY_SPEND_USD=0` in `.env` to turn it off.
- **Keys stay in `.env`** on your machine or host.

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
  [xAI's docs](https://docs.grok.com/developers/models) for current ones.
- **Other providers.** Set `provider.kind: openai_compat` and `provider.base_url` to use OpenAI,
  OpenRouter, or a local model served by Ollama or LM Studio. Set `provider.api_key_env` to the
  `.env` variable holding its key. Web and X search are xAI-only.
- **Search.** `features.web_search` and `features.x_search` turn each search on or off.
- **Memory.** `features.memory_turns` sets how many exchanges Kit remembers per chat; 0 turns
  memory off. Memory lives in RAM unless you set `features.memory_path` to a SQLite file.
- **Name.** `name` (or `KITBOT_NAME` in `.env`): what the bot is called and answers to.
- **Limits.** `limits.user_requests`, `limits.per_seconds` and `limits.daily_spend_usd`.
- **Music links.** `features.music_links: true`.

Environment variables in `.env` override `config.yaml`; see [.env.example](.env.example). Kit
stops with a clear error if `config.yaml` has a setting it doesn't know, so a typo can't
silently leave a default in place.

### What it costs

xAI bills per token, per search call and per image, and reports the cost of every request. Kit
adds those costs up against the daily cap, including requests xAI bills but doesn't answer
(such as one its usage policy blocks).

As a guide, with the default model at December 2026 prices: a short answer that doesn't search
costs about $0.001, and an answer that searches the web costs $0.02 to $0.04, because the search
results add thousands of tokens to the question. Images cost a few cents each. So the default
$2 cap covers roughly 50 to 100 searched answers a day. To spend less, turn off
`features.web_search` and `features.x_search`. See
[xAI's pricing](https://docs.grok.com/developers/pricing) for current rates. The spend total
lives in memory, so it restarts at zero if Kit restarts.

## Hosting

Kit answers only while it runs. Telegram, Discord and Slack need only a machine that stays on,
such as a home server, a Raspberry Pi or a small VPS; GroupMe also needs a public HTTPS
address. [Keep Kit running](docs/setup.md#keep-kit-running) covers Docker and Render.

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
