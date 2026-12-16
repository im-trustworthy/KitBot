# Set up Kit on Discord

| | |
| --- | --- |
| **Time** | about 10 minutes |
| **You need** | git, uv, an xAI API key, a Discord account with **Manage Server** permission on the server |
| **Public URL** | not needed: Kit connects to Discord itself |
| **Fills in** | `XAI_API_KEY`, `DISCORD_BOT_TOKEN`, `KITBOT_ALLOWED_CHATS` in `.env` |
| **Chat ID format** | `discord:<server id>` for a whole server, or `discord:<channel id>` for one channel |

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

## 3. Create the application *(Browser)*

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and sign in.
2. Choose **New Application**, name it `Kit`, accept the terms, and choose **Create**.

## 4. Get the bot token and turn on message reading *(Browser, then Edit .env)*

1. In the left menu, open **Bot**.
2. Choose **Reset Token**, confirm, and copy the token. Discord shows it only once.
3. Paste it into `.env`:

   ```
   DISCORD_BOT_TOKEN=MTI...
   ```

4. On the same page, under **Privileged Gateway Intents**, turn on **Message Content Intent**
   and choose **Save Changes**. Kit needs it to read messages that start with `kit`.

> Rather not turn the intent on? Skip item 4 and add this to a `config.yaml` file in the Kit
> folder. Kit then sees only messages that @mention it, and direct messages.
>
> ```yaml
> platforms:
>   discord:
>     message_content: false
> ```

## 5. Invite the bot to your server *(Browser)*

1. In the left menu, open **OAuth2**, then the **URL Generator**.
2. Under **Scopes**, tick `bot`.
3. Under **Bot Permissions**, tick **View Channels**, **Send Messages**, **Send Messages in
   Threads**, **Read Message History** and **Attach Files**.
4. Copy the **Generated URL** at the bottom, open it, pick your server, and choose
   **Authorize**.

**You should see** the bot in the server's member list, shown as offline until Kit starts.

## 6. Check the setup *(Terminal)*

```bash
uv run kitbot check
```

**You should see** these lines among the output:

```
api key:   XAI_API_KEY is set
discord:   on
```

## 7. Start Kit *(Terminal)*

```bash
uv run kitbot
```

**You should see** `discord: connected as` followed by the bot's name, and the bot shows as
online in Discord. Leave Kit running. AI agents: run it in the background and keep reading its
output.

## 8. Allow your server or channel *(Discord, then Terminal)*

1. In a channel the bot can see, send `kit hello`.
2. Kit replies *I'm not switched on in this chat yet* with the channel's ID. Kit's log shows
   it, then the server's ID in parentheses:
   `ignoring chat not on the allowlist: discord:<channel id> (or, to allow a wider scope instead: discord:<server id>)`.
3. *(Terminal)* Allow one of them. The channel ID allows just that channel and its threads; the
   server ID allows every channel in the server.

   ```bash
   uv run kitbot allow discord:<channel id>
   ```

4. *(Terminal)* Restart Kit: press Ctrl+C, then run `uv run kitbot` again.

**You should see** the ID on the `allowlist:` line of `uv run kitbot check`.

## 9. Try it *(Discord)*

- `kit, what's the weather in Lima?` gets an answer, with source links.
- `kit image a lighthouse at dawn` gets a picture.
- `@Kit tell me a joke` works too, as does replying to one of Kit's messages.
- `kit help` lists what Kit can do.

That's it. To keep Kit running after you close the terminal, see
[Keep Kit running](../setup.md#keep-kit-running).

### Give it another name *(Edit .env, optional)*

Set `KITBOT_NAME` in `.env`, such as `KITBOT_NAME=Jarvis`, and restart Kit. It then answers to
`jarvis, ...` instead of `kit, ...`. Also change the bot's **Username** on the **Bot** page of the Developer Portal.

## 10. Lock it down *(Browser, optional)*

So that only you can add the bot to servers: in the Developer Portal, open **Installation** and
set **Install Link** to **None**, then open **Bot** and turn off **Public Bot**. (Discord
refuses to make a bot private while it still has an install link.)

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `discord stopped: LoginFailure: Improper token has been passed.` | The token is wrong. Redo step 4, items 1 to 3. |
| `discord stopped: PrivilegedIntentsRequired` | Turn on **Message Content Intent** and save (step 4, item 4), or set `message_content: false`. |
| `discord:   off` from `uv run kitbot check` | `DISCORD_BOT_TOKEN` is empty, or you're running Kit from a folder without that `.env`. |
| The bot is online, but `kit hello` gets nothing and the log shows nothing | The bot can't see that channel. Check the channel's permissions for the bot, or try `@Kit hello`. |
| `discord: send failed: 403 Forbidden (error code: 50013): Missing Permissions` | The bot can read the channel but can't post there. Give it **Send Messages** (and **Attach Files** for images) in that channel. |

## What Kit sees on Discord

- With the Message Content intent on, Discord sends Kit every message in channels it can see.
  Kit acts only on messages that start with `kit`, end with `, kit?`, @mention it, reply to it,
  or use a slash-style command such as `/ask`.
- Kit replies to the message that called it, without pinging anyone.
- Bots in more than 100 servers need Discord's verification to keep the Message Content intent.
