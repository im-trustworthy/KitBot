# Set up Kit on Slack

| | |
| --- | --- |
| **Time** | about 10 minutes |
| **You need** | git, uv, an xAI API key, permission to install apps in the Slack workspace (some workspaces need an admin to approve) |
| **Public URL** | not needed: Kit connects with Slack's Socket Mode |
| **Fills in** | `XAI_API_KEY`, `SLACK_APP_TOKEN` (`xapp-...`), `SLACK_BOT_TOKEN` (`xoxb-...`), `KITBOT_ALLOWED_CHATS` in `.env` |
| **Chat ID format** | `slack:<channel id>` for one channel, or `slack:<team id>` for the whole workspace |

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

## 3. Create the Slack app from a manifest *(Browser)*

1. Open [api.slack.com/apps](https://api.slack.com/apps) and choose **Create New App**, then
   **From a manifest**.
2. Pick your workspace and choose **Next**.
3. Choose the **YAML** tab, replace everything in the box with the manifest below, and choose
   **Next**, then **Create**.

```yaml
display_information:
  name: Kit
features:
  bot_user:
    display_name: Kit
    always_online: true
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
oauth_config:
  scopes:
    bot:
      - app_mentions:read
      - channels:history
      - groups:history
      - im:history
      - chat:write
      - files:read
      - files:write
      - users:read
settings:
  event_subscriptions:
    bot_events:
      - app_mention
      - message.channels
      - message.groups
      - message.im
  interactivity:
    is_enabled: false
  socket_mode_enabled: true
```

## 4. Get the app-level token *(Browser, then Edit .env)*

1. On the app's **Basic Information** page, scroll to **App-Level Tokens** and choose
   **Generate Token and Scopes**.
2. Name it `socket`, choose **Add Scope**, pick `connections:write`, and choose **Generate**.
3. Copy the token (it starts with `xapp-`) into `.env`:

   ```
   SLACK_APP_TOKEN=xapp-...
   ```

## 5. Install the app and get the bot token *(Browser, then Edit .env)*

1. In the left menu, open **Install App** and choose **Install to** your workspace, then
   **Allow**. If your workspace needs approval, Slack sends the request to an admin; continue
   once it's approved.
2. Copy the **Bot User OAuth Token** (it starts with `xoxb-`) into `.env`:

   ```
   SLACK_BOT_TOKEN=xoxb-...
   ```

The two tokens are easy to swap by mistake: `xapp-` goes in `SLACK_APP_TOKEN`, `xoxb-` in
`SLACK_BOT_TOKEN`.

## 6. Check the setup *(Terminal)*

```bash
uv run kitbot check
```

**You should see** these lines among the output:

```
api key:   XAI_API_KEY is set
slack:     on
```

## 7. Start Kit *(Terminal)*

```bash
uv run kitbot
```

**You should see** `slack: connected to <workspace> (team ID T...) as kit`. Leave Kit running.
AI agents: run it in the background and keep reading its output.

## 8. Invite Kit to a channel and allow it *(Slack, then Terminal)*

1. In the channel, send `/invite @Kit`.
2. Send `kit hello`.
3. Kit replies *I'm not switched on in this chat yet* with the channel's ID. Kit's log shows
   it, then the workspace's ID in parentheses:
   `ignoring chat not on the allowlist: slack:C... (or, to allow a wider scope instead: slack:T...)`.
4. *(Terminal)* Allow one of them. The `C...` channel ID allows just that channel; the `T...`
   team ID allows the whole workspace.

   ```bash
   uv run kitbot allow slack:C0123ABCD
   ```

5. *(Terminal)* Restart Kit: press Ctrl+C, then run `uv run kitbot` again.

**You should see** the ID on the `allowlist:` line of `uv run kitbot check`.

## 9. Try it *(Slack)*

- `kit, what's the weather in Lima?` gets an answer, with source links.
- `kit image a lighthouse at dawn` gets a picture.
- `@Kit tell me a joke` works too. In a thread, Kit answers in the thread.
- You can also message Kit directly: find it under **Apps** in the sidebar. Direct messages have
  their own ID (`slack:D...`), which Kit reports the first time; add it like the channel's.

That's it. To keep Kit running after you close the terminal, see
[Keep Kit running](../setup.md#keep-kit-running).

### Give it another name *(Edit .env, optional)*

Set `KITBOT_NAME` in `.env`, such as `KITBOT_NAME=Jarvis`, and restart Kit. It then answers to
`jarvis, ...` instead of `kit, ...`. Also change the display name under **App Home** in the app's settings.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `slack stopped: SlackApiError: ... 'error': 'invalid_auth'` | A token is wrong. Check that `xoxb-` is in `SLACK_BOT_TOKEN` and `xapp-` is in `SLACK_APP_TOKEN` (steps 4 and 5). |
| An error mentioning `apps.connections.open` or `not_allowed_token_type` | The app-level token is wrong or lacks `connections:write`. Redo step 4. |
| `slack:     off` from `uv run kitbot check` | One of the two tokens is empty, or you're running Kit from a folder without that `.env`. |
| `kit hello` gets nothing and Kit's log shows nothing | Kit isn't in the channel: send `/invite @Kit`. If you edited the scopes or events, reinstall the app (**Install App**, then **Reinstall**). |
| Kit says *I couldn't open that picture* | The app was made before Kit could read pictures. Add `files:read` under **OAuth & Permissions**, then reinstall the app. |
| `slack: send failed: not_in_channel` | Invite Kit to the channel with `/invite @Kit`. |
| Kit calls everyone "someone" | The app lacks `users:read`. Add it under **OAuth & Permissions** and reinstall. |

## What Kit sees on Slack

| Scope or event | What it's for |
| --- | --- |
| `app_mentions:read`, `app_mention` | @mentions of Kit |
| `channels:history`, `message.channels` | `kit, ...` in public channels |
| `groups:history`, `message.groups` | `kit, ...` in private channels |
| `im:history`, `message.im` | direct messages to Kit |
| `chat:write` | replying |
| `files:read` | reading a picture someone sends with a question for Kit (only then) |
| `files:write` | posting generated pictures and videos |
| `users:read` | showing the sender's name to the AI |

With the `message.*` events, Slack sends Kit every message in channels it has joined; Kit acts
only on messages that call it. For a bot that only ever sees @mentions, remove the three
`message.*` events and the `*:history` scopes from the manifest and reinstall.
