# AGENTS.md

Instructions for coding agents and contributors working on Kit (`kitbot`), a self-hosted AI bot
for group chats on Telegram, Discord, Slack and GroupMe.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (it installs the right Python, 3.11 or newer; `.python-version`
  pins 3.12 for development).
- For a live run: an xAI API key, plus a token for at least one chat platform.
- For committing: `gitleaks` (`brew install gitleaks`), which the pre-commit hook runs.

## Setup

```bash
uv sync                               # creates .venv with runtime and dev dependencies
cp .env.example .env                  # then fill in keys; .env is git-ignored
git config core.hooksPath .githooks   # once per clone: enables the publish sweep hooks
```

## Configuration

Settings are layered: `src/kitbot/defaults.yaml` (built-in), then an optional `config.yaml`
(see `config.example.yaml`), then environment variables from `.env` (see `.env.example`).

- Secrets come only from environment variables: `XAI_API_KEY`, `TELEGRAM_BOT_TOKEN`,
  `DISCORD_BOT_TOKEN`, `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `GROUPME_BOT_ID`, `GROUPME_BOTS`,
  `GROUPME_CALLBACK_SECRET`, `GROUPME_ACCESS_TOKEN`.
- A platform starts when its secrets are set (`enabled: auto`).
- `KITBOT_ALLOWED_CHATS` lists the chats the bot may answer in, as `platform:id`.
- `KITBOT_NAME` (or `name` in `config.yaml`) renames the bot; it then answers to that name.
  Personas write `{name}` in their system prompt so the rename reaches the model.
- `config.yaml` may only use keys that exist in `defaults.yaml`; unknown keys are an error.

## Run

```bash
uv run kitbot              # every platform whose tokens are set
uv run kitbot console      # local REPL that behaves like a group chat (--direct: no trigger word)
uv run kitbot check        # print the effective config and platform status, never secrets
uv run kitbot allow telegram:-100123   # add one chat to KITBOT_ALLOWED_CHATS in .env
uv run kitbot setup        # interactive wizard for a person at a terminal (refuses without one)
uv run kitbot run --only telegram,discord
uv run kitbot dashboard    # local page: personality, abilities, test chat, run and host
uv run kitbot mcp          # MCP server over stdio for AI apps (--show-config: what to add)
uv run kitbot ship         # send settings and secrets to the Render service, then redeploy
uv run kitbot ship --env-file kit.env   # the same variables in a file, for any other host
```

On a host, `KITBOT_SETTINGS` carries all of `config.yaml` (YAML, JSON or base64) and applies
after `config.yaml` and before the other environment variables. `kitbot ship` builds it.

## Setting Kit up for someone

When a person asks you to set Kit up, follow `docs/setup.md` and the guide for their chat app
in `docs/platforms/`. Each step there is labeled *(Terminal)* (you run it) or with the place a
person must act (*(Browser)*, *(Telegram app)*, *(Edit .env)*...), and most end with
**You should see**, so you can confirm each step before the next.

- Run the terminal steps yourself; hand the person the other steps one at a time and wait.
- `uv run kitbot setup` is an interactive wizard for a person at their own terminal. It needs a
  TTY, so you can't drive it; offer it to a person who would rather answer questions, and
  follow the guides yourself.
- Let the person paste secrets into `.env`. If they paste one into the chat, write it to `.env`
  and never repeat it. Never print `.env` or commit it; `uv run kitbot check` shows what is set
  without showing values.
- Prove the xAI key first: `printf 'say hi\nexit\n' | uv run kitbot console --direct`.
- Run `uv run kitbot` in the background and read its log. After the person says `kit hello` in
  their group, the log prints `ignoring chat not on the allowlist: <id>`; run
  `uv run kitbot allow <id>` with that first ID and restart Kit. (On Discord and Slack the line
  also names the server or workspace in parentheses; allow that instead only if the person
  wants every channel.)
- If the person wants another name for the bot, set `KITBOT_NAME` in `.env`.
- Never set `KITBOT_ALLOWED_CHATS=*` or raise the spend cap unless the person asks.
- `uv run kitbot dashboard` is for the person (it opens their browser). Point them to it for
  tuning the personality and abilities; make changes yourself in `config.yaml`.
- Never create a hosting service or run `kitbot ship` unless the person asks: hosting costs
  money. To put Kit online, follow `docs/hosting.md`.
- If you have Kit's MCP tools (`get_status`, `set_personality`, `ask_bot`...), use them instead
  of editing files: they check each change and restart a running bot. The same rules apply,
  and `ship_to_render` only when the person asks. To connect them, see `docs/mcp.md`.

The shortest path, on Telegram: `uv sync`, `cp .env.example .env`, the person adds
`XAI_API_KEY` and a `TELEGRAM_BOT_TOKEN` from @BotFather (with `/setprivacy` set to Disable),
run `uv run kitbot`, the person adds the bot to a group and says `kit hello`, you add the
logged ID with `uv run kitbot allow <id>` and restart. Full steps: `docs/platforms/telegram.md`.

## Test and lint

```bash
uv run pytest              # offline: a fake provider and mocked HTTP; no keys needed
uv run ruff check .
uv run ruff format --check .
python3 scripts/sweep.py   # publish sweep; must report clean before any commit
```

The git hooks and the publish sweep's private term list are for maintainers. Contributors
without that list can skip `git config core.hooksPath`; CI runs the same checks on every pull
request.

CI (`.github/workflows/ci.yml`) runs ruff and pytest on Python 3.11 to 3.13.
`.github/workflows/sweep.yml` runs the publish sweep and a secret scan.

## Project layout

```
src/kitbot/
  app.py               CLI entry point; builds the bot and runs the enabled adapters in one loop
  config.py            defaults.yaml + config.yaml + KITBOT_SETTINGS + environment, validation
  hosting.py           KITBOT_SETTINGS and the host's variables; `kitbot ship` to Render
  mcp_server.py        `kitbot mcp`: tools for AI apps, sharing the dashboard's store and runner
  envfile.py           reads and edits .env (used by `kitbot allow` and the wizard)
  running.py           per-chat-app locks in .kitbot/: no second copy, and status sees a running Kit
  setup.py             `kitbot setup`: the wizard, key checks, and switching chats on
  defaults.yaml        built-in settings, including the default model IDs
  core/
    message.py         IncomingMessage, Reply, Image: the only shapes adapters see
    router.py          trigger word / @mention / slash command -> chat, image, edit or video
    bot.py             Bot.handle(): allowlist, rate limit, spend cap, provider call, memory
    memory.py          last N triggered exchanges per chat (in RAM, or SQLite)
    limits.py          allowlist, per-user rate limit, daily spend cap
    persona.py         persona YAML loading and validation; `personality` overrides
  providers/
    base.py            Provider interface, request/result types, errors
    xai.py             xAI Responses API (search tools, pictures in), images, edits, video
    openai_compat.py   any OpenAI-compatible Chat Completions API
    http.py            shared HTTP error and image helpers
  adapters/            one file per platform: console, telegram, discord, slack, groupme;
                       health.py answers a host's health checks on $PORT
  dashboard/           `kitbot dashboard`: FastAPI on 127.0.0.1 with a token, one HTML page
  modules/             optional add-ons; music_links.py replies to song links with song.link
  personas/            built-in persona YAML files (default.yaml, examples/)
tests/                 pytest suite; conftest.py has FakeProvider and message()
                       fake_telegram.py: a stand-in Telegram Bot API server, for end-to-end tests
docs/setup.md          setup hub: requirements, agent rules, dashboard, common problems
docs/hosting.md        running Kit on this computer, on Render, or on any Docker host
docs/mcp.md            connecting Kit to an AI app over MCP
docs/platforms/        one step-by-step setup guide per chat app
scripts/sweep.py       publish sweep run by the git hooks and CI
```

## Invariants: do not break these

1. **Only triggered messages leave the chat.** `Router.route()` returning `None` means the
   message is dropped: never sent to a provider, stored, or logged. Adapters attach pictures
   as `Picture` objects that download only when the bot calls `fetch()`, after routing, the
   allowlist and the limits. A module may act on untriggered messages only if it sends nothing
   off the machine (music links build a URL locally).
2. **No message content in logs** unless `logging.log_content` is true. Log chat keys, token
   counts and costs, not text, user names or prompts. Provider errors must not echo the prompt.
3. **The allowlist is checked before any provider call.** Only the `console` platform is exempt.
4. **The rate limit and the daily spend cap are checked before any provider call**, and every
   call's cost is recorded with `Limits.record_spend()`.
5. **Adapters hold no model logic, and the core holds no platform logic.** Adapters build an
   `IncomingMessage`, call the handler, and send the `Reply`. Nothing under `core/` or
   `providers/` imports a platform library.
6. **Secrets come only from environment variables.** Never read them from `config.yaml`, print
   them, or log them.
7. **No model IDs in Python code.** They live in `defaults.yaml` and user config.
8. **Personas never impersonate real people.** Built-in personas are fictional characters.
9. **Tests stay offline.** Use `FakeProvider` and `httpx.MockTransport`; no real API calls.
10. **The publish sweep stays clean.** Run `python3 scripts/sweep.py` before committing and never
    bypass the hooks with `--no-verify`. No to-do markers, notes files, or personal details in the
    repo. `CLAUDE.md` contains only `@AGENTS.md`.

## Adding a platform

1. Add `src/kitbot/adapters/<platform>.py` with an `Adapter` subclass whose `run()` connects and
   serves until cancelled, cleaning up in `finally`.
2. Set `addressed=True` on messages the platform marks as aimed at the bot (mention, reply, DM),
   and strip the mention markup from the text.
3. Register its secrets in `PLATFORM_SECRETS` (`config.py`), build it in `adapters/__init__.py`,
   and add it to `defaults.yaml` and `config.example.yaml`.
4. Add tests and a `docs/platforms/<platform>.md` guide in the same step-by-step format as the
   others, and link it from the tables in `README.md` and `docs/setup.md`.
