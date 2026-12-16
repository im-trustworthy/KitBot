# Set up Kit on GroupMe

| | |
| --- | --- |
| **Time** | about 15 minutes |
| **You need** | git, uv, an xAI API key, a GroupMe account in the group, and a public HTTPS address for Kit (this guide uses a free tunnel to test, then Render to keep it running) |
| **Public URL** | needed: GroupMe sends each message to Kit over HTTPS |
| **Fills in** | `XAI_API_KEY`, `GROUPME_CALLBACK_SECRET`, `GROUPME_BOT_ID`, `KITBOT_ALLOWED_CHATS`, and optionally `GROUPME_ACCESS_TOKEN` in `.env` |
| **Chat ID format** | `groupme:<group id>`, like `groupme:12345678` |

Each step says where it happens: *(Terminal)* steps are commands, the rest are done by a person.
AI agents: read [For AI agents](../setup.md#for-ai-agents-helping-someone-set-up-kit) first.

Prefer answering questions? After step 1, run `uv run kitbot setup`: it walks through the same
steps, checks each token as you paste it, and switches the bot on in your group. Come back here
if something goes wrong.

GroupMe bots can't be @mentioned, so people call Kit by name: `kit, ...`.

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

## 3. Make a callback secret *(Terminal, then Edit .env)*

GroupMe doesn't sign the messages it sends to bots, so Kit only accepts them at a secret
address. Generate a random secret:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Put it in `.env`. You'll also paste it into GroupMe in step 5, as part of the callback URL.

```
GROUPME_CALLBACK_SECRET=<the secret>
```

## 4. Open a tunnel to test from your computer *(Terminal)*

A tunnel gives your computer a temporary public HTTPS address. This guide uses Cloudflare's
free quick tunnel; any HTTPS tunnel works.

1. Install `cloudflared`. On macOS: `brew install cloudflared`. Other systems: see
   [Cloudflare's downloads](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/).
2. Start the tunnel in its own terminal and leave it running:

   ```bash
   cloudflared tunnel --url http://localhost:8080
   ```

**You should see** an address like `https://some-random-words.trycloudflare.com` in its output.
AI agents: run the tunnel in the background and read the address from its output.

Quick-tunnel addresses change every time the tunnel restarts. That's fine for testing; step 10
moves Kit to a permanent address.

## 5. Create the GroupMe bot *(Browser, then Edit .env)*

1. Sign in at [dev.groupme.com](https://dev.groupme.com), open **Bots**, and choose
   **Create Bot**.
2. Pick the group, and name the bot `Kit`.
3. Set **Callback URL** to your tunnel address, then `/groupme/`, then the secret from step 3:

   ```
   https://some-random-words.trycloudflare.com/groupme/<the secret>
   ```

4. Submit, then copy the **Bot ID** into `.env`:

   ```
   GROUPME_BOT_ID=<bot id>
   ```

## 6. Check the setup *(Terminal)*

```bash
uv run kitbot check
```

**You should see** these lines among the output:

```
api key:   XAI_API_KEY is set
groupme:   on
```

## 7. Start Kit *(Terminal)*

```bash
uv run kitbot
```

**You should see** `groupme: listening on 0.0.0.0:8080 (callback path /groupme/<secret>)`.
Leave Kit running. AI agents: run it in the background and keep reading its output.

Then check that GroupMe can reach Kit, using your tunnel address:

```bash
curl https://some-random-words.trycloudflare.com/healthz
```

**You should see** `{"ok":true}`.

## 8. Allow the group *(GroupMe, then Terminal)*

1. Send `kit hello` in the group.
2. Kit replies *I'm not switched on in this chat yet* with the group's ID, such as
   `groupme:12345678`. The same ID appears in Kit's log:
   `ignoring chat not on the allowlist: groupme:12345678`.
3. *(Terminal)* Allow it:

   ```bash
   uv run kitbot allow groupme:12345678
   ```

4. *(Terminal)* Restart Kit: press Ctrl+C, then run `uv run kitbot` again. Leave the tunnel
   running, so its address doesn't change.

**You should see** the ID on the `allowlist:` line of `uv run kitbot check`.

## 9. Try it *(GroupMe)*

- `kit, what's the weather in Lima?` gets an answer, with source links.
- `kit image a lighthouse at dawn` gets a picture once you've done the optional image step
  below; until then, Kit replies with a note.
- `kit help` lists what Kit can do.

### Let Kit post images *(Browser, then Edit .env, optional)*

GroupMe only shows images uploaded to its own image service, which needs your personal access
token. At the top of [dev.groupme.com](https://dev.groupme.com), choose **Access Token**, copy
it, and add it to `.env`, then restart Kit. Treat it like a password: it acts as your account.

```
GROUPME_ACCESS_TOKEN=<your access token>
```

## 10. Make it permanent on Render *(Browser, optional)*

The tunnel only works while your computer is on. To keep Kit running, deploy it to
[Render](https://render.com) with the Blueprint in `render.yaml`. It uses Render's smallest
paid instance (0.5c-512mb), because the free plan sleeps when idle and misses messages.

1. Put your copy of Kit on GitHub, for example by forking the repository.
2. In the [Render dashboard](https://dashboard.render.com), choose **New**, then **Blueprint**,
   connect GitHub, and pick your repository.
3. Fill in the values it asks for, the same ones as in your `.env`: `XAI_API_KEY`,
   `KITBOT_ALLOWED_CHATS`, `GROUPME_BOT_ID` and `GROUPME_CALLBACK_SECRET`. Then deploy.
4. When the deploy is live, Render shows the service's address, like
   `https://kitbot-xxxx.onrender.com`. Check it with
   `curl https://kitbot-xxxx.onrender.com/healthz`, which should print `{"ok":true}`.
5. At [dev.groupme.com](https://dev.groupme.com), open **Bots**, edit your bot, and change the
   **Callback URL** to `https://kitbot-xxxx.onrender.com/groupme/<the secret>`.
6. Stop the copy of Kit and the tunnel on your computer.

To post images, add `GROUPME_ACCESS_TOKEN` under the service's **Environment** tab. Kit's log
is under the service's **Logs** tab.

### Give it another name *(Edit .env, optional)*

Set `KITBOT_NAME` in `.env`, such as `KITBOT_NAME=Jarvis`, and restart Kit. It then answers to
`jarvis, ...` instead of `kit, ...`. Also edit the bot's **Name** at [dev.groupme.com](https://dev.groupme.com).

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `error: GROUPME_CALLBACK_SECRET must be at least 16 random characters` | Redo step 3. |
| `groupme:   missing GROUPME_BOT_ID` (or another name) from `uv run kitbot check` | Add the value it names to `.env`. |
| `groupme: no bot for group ...; add it to GROUPME_BOTS` in Kit's log | You set `GROUPME_BOTS` but left that group out. Add it, as in [Several groups](#several-groups). |
| `could not listen on port 8080` | Another program is using the port. Stop it, or set `PORT` in `.env` to a free port and start the tunnel on that port. |
| `groupme: rejected a callback with the wrong secret` in Kit's log | The secret in the bot's Callback URL doesn't match `GROUPME_CALLBACK_SECRET`. Fix the URL at dev.groupme.com. |
| `kit hello` gets nothing and Kit's log shows nothing | GroupMe can't reach Kit. Check that the tunnel is running, that `curl <address>/healthz` works, and that the bot's Callback URL uses the current tunnel address. |
| `groupme: post failed with HTTP 404` | `GROUPME_BOT_ID` is wrong, or the bot was deleted. |
| Kit replies *posting images to GroupMe needs GROUPME_ACCESS_TOKEN* | Do the optional image step. |

## Several groups

A GroupMe bot belongs to one group. For several groups, create one bot per group, all with the
same callback URL, and list each group with its bot in `.env`, as `group_id:bot_id` pairs
separated by commas:

```
GROUPME_BOTS=12345678:<bot id for that group>,87654321:<bot id for that group>
```

Once `GROUPME_BOTS` is set, Kit ignores `GROUPME_BOT_ID`, so list your first group there too.
Kit never answers a group through another group's bot: a group missing from the list gets no
reply. Allow each group with `uv run kitbot allow groupme:<group id>`. On Render, add
`GROUPME_BOTS` under the service's **Environment** tab.

## What Kit sees on GroupMe

- GroupMe sends Kit every message in the group. Kit acts only on messages that start with
  `kit` or end with `, kit?`; the rest never reach the AI and aren't logged.
- Kit splits replies longer than GroupMe's 1,000-character limit into several messages.
- Kit listens on port 8080, or on `PORT` if it's set (Render sets it).
