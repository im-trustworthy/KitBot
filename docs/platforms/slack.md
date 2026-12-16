# Slack

Kit uses Bolt in Socket Mode, so it needs no public URL. It needs two tokens: a bot token
(`xoxb-...`) and an app-level token (`xapp-...`).

## 1. Create the app from a manifest

1. Open [api.slack.com/apps](https://api.slack.com/apps), choose **Create New App > From a
   manifest**, and pick your workspace.
2. Paste this manifest (change the name if you like):

   ```yaml
   display_information:
     name: Kit
   features:
     bot_user:
       display_name: Kit
       always_online: true
     app_home:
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
         - files:write
         - users:read
   settings:
     event_subscriptions:
       bot_events:
         - app_mention
         - message.channels
         - message.groups
         - message.im
     socket_mode_enabled: true
     interactivity:
       is_enabled: false
   ```

## 2. Get the tokens

1. Under **Basic Information > App-Level Tokens**, choose **Generate Token and Scopes**, add
   the `connections:write` scope, and copy the token (it starts with `xapp-`).
2. Under **Install App**, install the app to your workspace and copy the **Bot User OAuth
   Token** (it starts with `xoxb-`).
3. Put both in `.env`:

   ```
   SLACK_BOT_TOKEN=xoxb-...
   SLACK_APP_TOKEN=xapp-...
   ```

## 3. Run it and allow your channel or workspace

```bash
uv run kitbot
```

Invite Kit to a channel with `/invite @Kit`, then say `kit hello`. Kit replies with the
channel's ID, such as `slack:C0123ABCD`. Allow that channel, or the whole workspace by its team
ID (`slack:T0123ABCD`, shown in Kit's log when it connects):

```
KITBOT_ALLOWED_CHATS=slack:C0123ABCD
```

## What each permission is for

| Scope or event | Why |
| --- | --- |
| `app_mentions:read`, `app_mention` | @mentions of Kit |
| `channels:history`, `message.channels` | "kit, ..." in public channels |
| `groups:history`, `message.groups` | "kit, ..." in private channels |
| `im:history`, `message.im` | direct messages to Kit |
| `chat:write` | replying |
| `files:write` | posting generated images |
| `users:read` | showing the sender's name to the model |

For a mention-only bot, drop the three `message.*` events and the `*:history` scopes. Slack then
sends Kit only @mentions. With the `message.*` events, Slack delivers every message in channels
Kit has joined to your bot process; Kit ignores every message that doesn't call it.

## Notes

- Kit replies in the thread when it's called from a thread.
- The allowlist ID format is `slack:<channel id>` or `slack:<team id>`.
