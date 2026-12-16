# Telegram

Kit connects to Telegram with long polling, so it needs no public URL. This is the quickest
platform to set up.

## 1. Create the bot

1. In Telegram, open [@BotFather](https://t.me/BotFather) and send `/newbot`.
2. Pick a display name (for example, Kit) and a username ending in `bot`.
3. Copy the token BotFather gives you into `.env`:

   ```
   TELEGRAM_BOT_TOKEN=123456789:AA...
   ```

## 2. Decide what the bot can see (privacy mode)

Telegram bots start with **privacy mode on**. In groups, the bot then only receives:

- commands addressed to it, such as `/ask@your_bot what's new?`;
- replies to its own messages.

That's enough to use Kit through `/ask`, `/image`, `/forget` and `/help` (Kit registers these
with Telegram, so they autocomplete) and by replying to Kit's messages.

To call Kit by name (`kit, ...`), turn privacy mode off: send `/setprivacy` to BotFather, pick
your bot, and choose **Disable**. Telegram then delivers every group message to your bot
process; Kit ignores every message that doesn't call it, so nothing else goes to the model.

Privacy mode applies when the bot joins a group. If you change it after adding the bot, remove
the bot from the group and add it again. Making the bot a group admin has the same effect as
turning privacy mode off.

## 3. Run it and allow your group

```bash
uv run kitbot
```

Add the bot to your group and say `kit hello` (or `/ask@your_bot hello` with privacy mode on).
Kit replies with the chat's ID. Group IDs are negative, so the line looks like
`telegram:-1001234567890`. Add it to `.env` and restart Kit:

```
KITBOT_ALLOWED_CHATS=telegram:-1001234567890
```

Separate several chats with commas. Direct messages to the bot use your user ID, which Kit
also reports the first time.

## Tips

- After adding the bot to your groups, send BotFather `/setjoingroups` and choose **Disable**,
  so nobody else can add it to theirs.
- Kit turns link previews off, so search sources don't fill the chat with cards.
- The allowlist ID format is `telegram:<chat id>`.
