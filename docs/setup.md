# Setting up Kit

Start here, then follow the guide for your chat app. Each guide takes you from nothing to a bot
answering in your group, one step at a time.

| Chat app | Time | Public URL needed | Guide |
| --- | --- | --- | --- |
| Telegram | about 5 minutes | No | [platforms/telegram.md](platforms/telegram.md) |
| Discord | about 10 minutes | No | [platforms/discord.md](platforms/discord.md) |
| Slack | about 10 minutes | No | [platforms/slack.md](platforms/slack.md) |
| GroupMe | about 15 minutes | Yes | [platforms/groupme.md](platforms/groupme.md) |

Not sure? Start with Telegram: it's the quickest, and you can add the others later to the same
running copy of Kit.

## The setup wizard

`uv run kitbot setup` covers the same steps as the guides by asking questions in the terminal:

- the bot's personality, name and daily spending cap;
- the xAI key, checked with xAI (and, if you agree, one test message that costs under a cent);
- each chat app's tokens, checked with that app: it tells you if Telegram's privacy mode is
  still on, gives you Discord's invite link, and notices swapped Slack tokens;
- for GroupMe, a callback secret and the callback URL to paste into GroupMe. That URL is the
  one secret the wizard shows, because you have to paste it.

It saves each answer to `.env` straight away, keeps values that already work, and never shows a
key on screen. At the end it connects to your chat apps without the model: say hello in each
group you want the bot in, and it asks whether to switch the bot on there (on Discord and Slack,
in that channel or the whole server or workspace). The wizard needs a person at the keyboard,
so AI agents should use the guides, or ask the person to run it in their own terminal.

The guides are still the place to look when something goes wrong: each has a Troubleshooting
table.

## What you need

- **A computer that stays on while Kit runs.** macOS or Linux; on Windows, use WSL.
- **git** and **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs
  the right Python for you. To install uv on macOS or Linux:

  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

- **An xAI API key** from [console.x.ai](https://console.x.ai). The account needs credits:
  add some under Billing before you start, or every request fails.
- **Permission to add a bot** to the group or server you want Kit in.

## How the guides are written

Every step says where it happens:

- ***(Terminal)*** steps are commands to run in the Kit folder. An AI agent can run these.
- ***(Browser)***, ***(Telegram app)***, ***(Slack)*** and the like are things a person clicks.
- ***(Edit .env)*** means pasting a value into the `.env` file in the Kit folder. Fill in the
  line that's already there, such as `XAI_API_KEY=`, rather than adding a second one: when a
  name appears twice, the last line wins, even if it's empty. Kit warns you if that happens.

The guides call the bot Kit. To give it another name, set `KITBOT_NAME` in `.env`; it then
answers to that name instead of `kit`.

Most steps end with **You should see**, which tells you what success looks like before you
move on. If you see something else, check the guide's **Troubleshooting** table, then
[Common problems](#common-problems) below.

## For AI agents helping someone set up Kit

If you are an AI coding agent walking a person through a guide, follow these rules.

1. **Run the *(Terminal)* steps yourself.** Give the person the other steps one at a time, in
   plain words, and wait for them to say it's done before you continue.
2. **Keep secrets out of the conversation.** Ask the person to paste API keys and tokens into
   `.env` themselves; open the file for them if you can. If they paste a secret into the chat
   anyway, write it into `.env` and don't repeat it, print it, or put it anywhere else.
   `.env` is git-ignored; never commit it.
3. **Never print `.env`.** To see what's set, run `uv run kitbot check`: it says whether each
   key is set and which chat apps will start, without showing any value.
4. **Prove the xAI key works before touching the chat app**, with
   `printf 'say hi\nexit\n' | uv run kitbot console --direct`. A line starting with `Kit>` (or
   the bot's name, if `KITBOT_NAME` is set) that isn't an error means it works.
5. **Run Kit in the background and read its log.** The log says when Kit has connected, and
   when someone talks to it in a chat that isn't allowed yet it prints
   `ignoring chat not on the allowlist: <id>`. Run `uv run kitbot allow <id>` with that one ID
   and restart Kit. On Discord and Slack the line also names a wider scope (the whole server or
   workspace) in parentheses; use the first ID unless the person wants every channel allowed.
   You don't need the person to read the ID back to you.
6. **Keep the guardrails.** Don't set `KITBOT_ALLOWED_CHATS=*` to skip the allowlist step,
   and don't raise the spending cap unless the person asks.
7. **Stop only the Kit process you started.** Two copies of Kit using the same bot token fight
   over messages.

## Running several chat apps at once

Follow each guide's steps for creating the bot and filling in `.env`; you only need to do the
shared steps (getting Kit and the xAI key) once. List every allowed chat in one
comma-separated line:

```
KITBOT_ALLOWED_CHATS=telegram:-1001234567890,discord:<server id>
```

Then one `uv run kitbot` starts every chat app whose tokens are set. To start only some of
them, run `uv run kitbot run --only telegram,discord`.

## Tune it in the dashboard

Once Kit answers in your chat, `uv run kitbot dashboard` opens a page on this computer for
everything else: its personality and instructions, how long and how playful its replies are,
which abilities are on (pictures, editing pictures, seeing pictures, videos, search), the
models, the allowed chats and the spending cap. Its test chat tries changes before you save
them. Saving writes `config.yaml` (and `.env` for the settings already there) and restarts Kit
if the dashboard started it.

Agents: the dashboard is for the person. Tell them the command; settings changes you make
yourself go in `config.yaml`, following `config.example.yaml`.

People who use an AI app such as Claude or Cursor can tune and run Kit from it instead:
[mcp.md](mcp.md) connects it.

## Keep Kit running

Kit answers only while it runs. Leaving the terminal open is fine for trying it out; to keep
it on around the clock, [docs/hosting.md](hosting.md) covers Render (one command to send each
change) and any other host that runs Docker.

## Common problems

These apply to every chat app. Each guide also has its own Troubleshooting table.

| What you see | What it means | What to do |
| --- | --- | --- |
| `error: set XAI_API_KEY in .env` | The key is missing. | Add `XAI_API_KEY` to `.env`, in the folder you run Kit from. |
| `No chat platform tokens found in .env` | No chat app is set up yet. | Finish the guide's token steps, then run `uv run kitbot check`. |
| `warning: XAI_API_KEY is in .env more than once` | A second line with the same name replaces the first. | Delete the line the warning names. |
| `kitbot check` shows `missing SLACK_APP_TOKEN` (or another name) | Some of that chat app's tokens are set, but not all. | Add the token it names to `.env`. |
| `Kit> Something went wrong on my end`, with `HTTP 400: Incorrect API key provided` in the log | The xAI key is wrong. | Copy the key again from [console.x.ai](https://console.x.ai). |
| `HTTP 401` or `HTTP 403` in the log | The key is revoked, blocked, or the account has no credits. | Check the key and billing at [console.x.ai](https://console.x.ai). |
| An error naming the model, or `HTTP 404`, in the log | The model ID was retired. | Set `KITBOT_MODEL` in `.env` to a current ID from [xAI's docs](https://docs.grok.com/developers/models). |
| `HTTP 429` in the log | xAI is rate-limiting the key. | Wait a minute, or check the key's limits. |
| Kit replies *I'm not switched on in this chat yet* | The chat isn't on the allowlist. | Run `uv run kitbot allow <id>` with the ID it gives, and restart Kit. |
| It still says that after you added the ID | Kit wasn't restarted, or the ID has a typo or lost its prefix. | Run `uv run kitbot check` and compare the `allowlist:` line with the ID. |
| Kit is silent and its log shows nothing | The message didn't call Kit, or never reached it. | Start the message with `kit`, then see the guide's Troubleshooting. |
| *Easy there. Give me 40s before the next one.* | That person hit the rate limit (5 requests a minute). | Wait, or raise `KITBOT_USER_REQUESTS`. |
| *I'm out of juice for today.* | The daily spending cap is used up. | Wait until 00:00 UTC, or raise `KITBOT_DAILY_SPEND_USD`. |
| *I can't help with that one.* | The provider's content filter declined. | Ask something else. |
| `config error: ...` | A setting in `config.yaml` or `.env` is invalid or misspelled. | The message names the setting, and suggests the right spelling. |
| `could not listen on port 8080` | Another program is using GroupMe's port. | Stop that program, or set `PORT` in `.env` to a free port (and use it in the callback URL). |
| `the daily spending cap can't see what this provider charges` | An `openai_compat` provider with no prices set. | Set `provider.input_usd_per_mtok` and `output_usd_per_mtok` in `config.yaml`. |
