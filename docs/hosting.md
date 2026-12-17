# Keeping Kit online

Kit answers only while it runs. There are three ways to run it, and you can move between them
at any time:

| Where | Cost | Good for |
| --- | --- | --- |
| [Your computer](#on-your-computer) | Free | Trying Kit, tuning its personality |
| [Render](#on-render) | About $7 a month | Always on, with one command (or button) to update |
| [Any other host](#on-any-other-host) | Depends on the host | Your own server, a Raspberry Pi, or another cloud |

Run only one copy of Kit per bot. Two copies with the same tokens answer every message twice
(on Telegram, the second copy fails with a "Conflict" error instead). On one computer, Kit
refuses to start a second copy from the same folder, but it can't see a hosted copy: stop the
copy on your computer once a hosted one is live.

## How a hosted Kit gets its settings

On your computer, Kit reads `.env` and `config.yaml`. A host has neither file: it gets
environment variables instead. Kit packs everything in `config.yaml` (the personality, the
abilities you switched on, the models and limits) into one variable, `KITBOT_SETTINGS`, and
your keys and tokens go as they are.

You never build these by hand:

- **The dashboard** (`uv run kitbot dashboard`) sends them to Render with **Send to Render**,
  or copies them for any other host with **Copy settings for your host**.
- **The terminal:** `uv run kitbot ship` sends them to Render, and
  `uv run kitbot ship --env-file kit.env` writes them to a file for any other host.

So the loop is: change something in the dashboard, try it in its test chat, save, and send it
to your host. Changes reach the hosted Kit only when you send them.

The variables include your keys. Paste them only into your host, and never commit `kit.env`
(git already ignores it).

## On your computer

*(Terminal)* From the Kit folder:

```bash
uv run kitbot
```

Or start it from the dashboard with **Start Kit**. Kit runs while the computer is awake and
that terminal is open. On a Mac, `caffeinate -i uv run kitbot` keeps the computer from
sleeping while Kit runs.

## On Render

Render runs Kit around the clock from your copy of the code on GitHub. The Blueprint in
`render.yaml` sets the service up; Kit's own `ship` command keeps its settings current.

It uses Render's smallest paid instance, about $7 a month. Render's free instances sleep after
15 minutes without web traffic, and chat apps don't count as web traffic, so a free instance
would drop off your chats.

### 1. Put your copy of Kit on GitHub *(Browser)*

Fork the repository on GitHub, or push your copy to a repository of your own. It can be
private.

### 2. Create the service from the Blueprint *(Browser)*

In the [Render dashboard](https://dashboard.render.com), choose **New**, then **Blueprint**.
Connect GitHub if Render asks, and pick your repository. Render reads `render.yaml` and asks
for one value, `XAI_API_KEY`: paste your xAI key. Then deploy.

**You should see** a service named `kitbot` go **Live**. Its **Logs** tab says
`no chat app tokens yet; waiting for settings (kitbot ship)`. That's expected: Kit is up and
waiting for the rest of its settings.

### 3. Make a Render API key *(Browser, then Edit .env)*

In Render, open **Account Settings**, then **API Keys**, and create a key. Add it to `.env` on
your computer:

```
RENDER_API_KEY=rnd_...
```

Or paste it in the dashboard under **Keys and chat apps** as **Render API key**. If you named
the service something other than `kitbot`, also set `RENDER_SERVICE=<its name>`.

### 4. Send your settings *(Terminal)*

```bash
uv run kitbot ship
```

**You should see** `Sending N settings to the Render service 'kitbot'...`, then
`Deploy started`, and after a minute `Live. Kit is running on Render with these settings.`
Render's **Logs** tab then shows Kit connecting to your chat apps, as on your computer.

In the dashboard, the same thing is **Run it**, then **On Render**, then **Send to Render**.

### 5. Stop the copy on your computer *(Terminal)*

Press Ctrl+C where Kit runs on your computer, or **Stop Kit** in the dashboard.

### Every change after that

Change it in the dashboard (or in `config.yaml` and `.env`), then **Send to Render** or
`uv run kitbot ship`. Sending sets the service's variables and restarts it with them; it
doesn't rebuild the code, so it takes seconds.

When you update Kit's code, push it to GitHub. Render rebuilds the service on each push.

## On any other host

Any host that can run a Docker image and set environment variables works. The steps are the
same everywhere; each host names its buttons differently.

### 1. Get your settings *(Terminal)*

```bash
uv run kitbot ship --env-file kit.env
```

**You should see** `Wrote N variables to kit.env`. The dashboard's **Copy settings for your
host** puts the same lines on your clipboard instead.

### 2. Run Kit there *(Your host)*

- **A cloud host:** create a service from your repository, using its `Dockerfile`. Add the
  variables from `kit.env` in the host's environment settings; many hosts accept the whole
  file pasted at once. If the host asks for a service type, a background worker is enough for
  Telegram, Discord and Slack; GroupMe needs a web service, because GroupMe calls Kit at a
  public HTTPS address. When a host gives Kit a web port (the `PORT` variable), Kit answers
  health checks on it at `/healthz`.
- **Your own server** (a home server, a Raspberry Pi, a VPS), from the Kit folder:

  ```bash
  docker build -t kitbot .
  docker run -d --name kitbot --restart unless-stopped --env-file kit.env kitbot
  docker logs -f kitbot
  ```

  For GroupMe, add `-p 8080:8080` and put the server behind HTTPS.

**You should see** Kit's usual start-up lines in the host's logs, such as
`discord: connected as ...`.

### 3. After a change *(Terminal, then Your host)*

Run `uv run kitbot ship --env-file kit.env` again, update the variables on the host, and
restart Kit there.

## Good to know

- **Memory and the spend total live in memory**, so a restart or a redeploy clears them: Kit
  forgets recent conversations, and the day's spend starts again from zero.
- **Kit's log never contains what people say**, only chat IDs, token counts and costs. You can
  read it in the host's log viewer.
- **A setting the host already has** with the same name as one Kit sends is replaced when you
  send. A variable you add on the host by hand that Kit doesn't send stays, and it wins over
  `KITBOT_SETTINGS`, as `.env` wins over `config.yaml` on your computer.
