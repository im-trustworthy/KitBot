# Discord

Kit connects to Discord's gateway with discord.py, so it needs no public URL.

## 1. Create the application and bot

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and choose
   **New Application**.
2. Under **Bot**, choose **Reset Token** and copy the token into `.env`:

   ```
   DISCORD_BOT_TOKEN=MTI...
   ```

3. Still under **Bot**, in **Privileged Gateway Intents**, turn on **Message Content Intent**.
   Kit needs it to read messages that start with its name.

   If you'd rather not grant it, set this in `config.yaml`. Kit then answers only @mentions,
   replies and direct messages:

   ```yaml
   platforms:
     discord:
       message_content: false
   ```

## 2. Invite the bot to your server

1. Under **OAuth2 > URL Generator**, tick the `bot` scope.
2. Under **Bot Permissions**, tick **View Channels**, **Send Messages**, **Send Messages in
   Threads**, **Read Message History** and **Attach Files**.
3. Open the generated URL and pick your server.

## 3. Run it and allow your server or channel

```bash
uv run kitbot
```

Say `kit hello` in a channel. Kit replies with the channel's ID, such as `discord:123...`.
You can allow that one channel, or the whole server by its server ID (turn on **Developer
Mode** in Discord's settings, then right-click the server and choose **Copy Server ID**):

```
KITBOT_ALLOWED_CHATS=discord:<server id>
```

Threads count as part of their parent channel, so allowing a channel also allows its threads.

## Notes

- Kit replies to the message that called it, without pinging anyone.
- Bots in more than 100 servers need Discord's verification to keep the Message Content intent.
- The allowlist ID format is `discord:<channel id>` or `discord:<server id>`.
