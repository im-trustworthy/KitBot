# Set up Kit on Telegram

| | |
| --- | --- |
| **Time** | about 5 minutes |
| **You need** | git, uv, an xAI API key, the Telegram app, a group you can add members to |
| **Public URL** | not needed: Kit fetches messages from Telegram itself |
| **Fills in** | `XAI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `KITBOT_ALLOWED_CHATS` in `.env` |
| **Chat ID format** | `telegram:<chat id>`; group IDs are negative, like `telegram:-1001234567890` |

Each step says where it happens: *(Terminal)* steps are commands, the rest are done by a person.
AI agents: read [For AI agents](../setup.md#for-ai-agents-helping-someone-set-up-kit) first.

Prefer answering questions? After step 1, run `uv run kitbot setup`: it walks through the same
steps, checks each token as you paste it, and switches the bot on in your group. Come back here
if something goes wrong.

## 1. Get Kit *(Terminal)*

```bash
git clone https://github.com/im-trustworthy/KitBot.git
cd KitBot
uv sync
cp .env.example .env
```

**You should see:** `uv run kitbot --version` prints `kitbot` and a version number. If `uv`
isn't found, install it first ([What you need](../setup.md#what-you-need)).

## 2. Add your xAI API key *(Browser, then Edit .env)*

1. Sign in at [console.x.ai](https://console.x.ai), open **API Keys**, create a key, and copy it.
   The account needs credits: if it has none, add some under **Billing**.
2. Paste it into `.env`, on the `XAI_API_KEY=` line that's already there (don't add a second
   one: the last line wins, even if it's empty):

   ```
   XAI_API_KEY=xai-...
   ```

3. *(Terminal)* Check that the key works:

   ```bash
   printf 'say hi\nexit\n' | uv run kitbot console --direct
   ```

**You should see** a line starting with `Kit>` and a short greeting. If it says
`Kit> Something went wrong on my end`, the log line just above says why; see
[Common problems](../setup.md#common-problems).

## 3. Create the bot *(Telegram app)*

1. Open a chat with [@BotFather](https://t.me/BotFather) and send `/newbot`.
2. Send a display name, such as `Kit`.
3. Send a username. It must end in `bot`, such as `ourgroup_kit_bot`.
4. BotFather replies with a token that looks like `123456789:AAH...`. Copy it into `.env`:

   ```
   TELEGRAM_BOT_TOKEN=123456789:AAH...
   ```

## 4. Let the bot hear its name *(Telegram app)*

Telegram bots start with **privacy mode** on, which hides ordinary group messages from them,
including ones that start with `kit`. Turn it off:

1. Send `/setprivacy` to @BotFather.
2. Pick your bot.
3. Choose **Disable**.

**You should see** BotFather confirm that the new status is disabled.

Telegram then delivers every group message to your copy of Kit, and Kit drops every message
that doesn't call it: those never reach the AI and aren't logged.

Do this before adding the bot to a group. Privacy mode is applied when the bot joins, so if the
bot is already in the group, remove it and add it again.

> Prefer to keep privacy mode on? Skip this step. Kit then only sees commands addressed to it,
> such as `/ask@ourgroup_kit_bot what's new?`, and replies to its own messages.

## 5. Check the setup *(Terminal)*

```bash
uv run kitbot check
```

**You should see** these lines among the output:

```
api key:   XAI_API_KEY is set
telegram:  on
```

## 6. Start Kit *(Terminal)*

```bash
uv run kitbot
```

**You should see** `telegram: connected as @ourgroup_kit_bot` (with your bot's username). Leave
Kit running. AI agents: run it in the background and keep reading its output.

## 7. Add Kit to your group and allow it *(Telegram app, then Terminal)*

1. In the group, tap the group's name, choose **Add members**, search for your bot's username,
   and add it.
2. Send `kit hello` in the group.
3. Kit replies *I'm not switched on in this chat yet* with the chat's ID, such as
   `telegram:-1001234567890`. The same ID appears in Kit's log:
   `ignoring chat not on the allowlist: telegram:-1001234567890`.
4. *(Terminal)* Allow it. This adds the ID to `KITBOT_ALLOWED_CHATS` in `.env`; run it once per
   group.

   ```bash
   uv run kitbot allow telegram:-1001234567890
   ```

5. *(Terminal)* Restart Kit: press Ctrl+C, then run `uv run kitbot` again.

**You should see** the ID on the `allowlist:` line of `uv run kitbot check`.

## 8. Try it *(Telegram app)*

- `kit, what's the weather in Lima?` gets an answer, with source links.
- `kit image a lighthouse at dawn` gets a picture.
- `kit help` lists what Kit can do.

That's it. To keep Kit running after you close the terminal, see
[Keep Kit running](../setup.md#keep-kit-running).

### Give it another name *(Edit .env, optional)*

Set `KITBOT_NAME` in `.env`, such as `KITBOT_NAME=Jarvis`, and restart Kit. It then answers to
`jarvis, ...` instead of `kit, ...`. Also send `/setname` to @BotFather to change the name people see.

## 9. Lock it down *(Telegram app, optional)*

Once Kit is in every group you want it in, send `/setjoingroups` to @BotFather, pick your bot,
and choose **Disable**. Kit stays in the groups it's already in, but nobody can add it to new
ones. (Kit wouldn't answer there anyway, but this keeps it out.) To add it to another group
later, set it back to **Enable** first.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `telegram stopped: InvalidToken: ... was rejected by the server` | The token is wrong or was revoked. In @BotFather, send `/mybots`, pick the bot, choose **API Token**, and copy it again. |
| `telegram:  off` from `uv run kitbot check` | `TELEGRAM_BOT_TOKEN` is empty, or you're running Kit from a folder without that `.env`. |
| Kit is silent when you write `kit ...` in the group, and its log shows nothing | Privacy mode is still on for that group. Redo step 4, then remove the bot from the group and add it again. Meanwhile, `/ask@your_bot ...` works. |
| `Conflict: terminated by other getUpdates request` in the log | Another program is using the same bot token, often a second copy of Kit. Stop the other one. |
| Kit answers direct messages but not the group | The group isn't allowed yet (step 7), or privacy mode is on (step 4). |

## What Kit sees on Telegram

- With privacy mode off, Telegram sends Kit every message in its groups. Kit acts only on
  messages that start with `kit`, end with `, kit?`, @mention the bot, reply to Kit, or use one
  of its commands.
- Kit registers `/ask`, `/image`, `/forget` and `/help` with Telegram, so they autocomplete.
- Direct messages to the bot work too. Their chat ID is the sender's user ID, which Kit reports
  the same way the first time.
- Kit turns link previews off, so source links don't fill the chat with cards.
