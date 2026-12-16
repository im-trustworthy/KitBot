# GroupMe

GroupMe calls your bot over HTTPS, so Kit needs a **public HTTPS URL**. Use a host such as
Render (see `render.yaml`) or Fly.io, or a tunnel for local testing.

GroupMe sends every message in the group to the callback URL; Kit ignores every message that
doesn't call it. GroupMe bots can't be @mentioned, so use the trigger word: `kit, ...`.

## 1. Choose a callback secret

GroupMe doesn't sign its callbacks, so Kit only accepts them on a secret path. Generate a long
random value:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Put it in `.env`:

```
GROUPME_CALLBACK_SECRET=<the value>
```

Kit refuses to start GroupMe with a secret shorter than 16 characters.

## 2. Get a public URL

- **Render:** deploy with the Blueprint in `render.yaml`. Your URL looks like
  `https://kitbot-xxxx.onrender.com`.
- **Local testing:** run `uv run kitbot`, then start a tunnel to port 8080, for example
  `cloudflared tunnel --url http://localhost:8080`, and use the HTTPS URL it prints.

Check it with `curl https://<your-host>/healthz`, which should return `{"ok":true}`.

## 3. Create the bot

1. Sign in at [dev.groupme.com](https://dev.groupme.com), open **Bots**, and choose **Create
   Bot**.
2. Pick the group, a name (Kit), and set the **Callback URL** to:

   ```
   https://<your-host>/groupme/<GROUPME_CALLBACK_SECRET>
   ```

3. Copy the **Bot ID** into `.env`:

   ```
   GROUPME_BOT_ID=<bot id>
   ```

## 4. Allow the group

Say `kit hello` in the group. Kit replies with the group's ID, such as `groupme:12345678`. Add
it to `.env` (or to the host's environment) and restart:

```
KITBOT_ALLOWED_CHATS=groupme:12345678
```

## Images

Posting images to GroupMe needs your personal access token, because images must first be
uploaded to GroupMe's image service. Copy it from the top of [dev.groupme.com](https://dev.groupme.com)
(**Access Token**) and set `GROUPME_ACCESS_TOKEN` in `.env`. It is a personal credential:
treat it like a password. Without it, Kit replies with a note instead of the image.

## Several groups

A GroupMe bot belongs to one group. For several groups, create one bot per group, all with the
same callback URL, and map each group to its bot in `config.yaml`:

```yaml
platforms:
  groupme:
    bots:
      "12345678": "<bot id for that group>"
      "87654321": "<bot id for that group>"
```

## Notes

- Kit splits replies longer than GroupMe's 1,000-character limit into several messages.
- The server listens on port 8080, or on `PORT` if it's set (Render sets it).
- The allowlist ID format is `groupme:<group id>`.
