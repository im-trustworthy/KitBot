# Run Kit from your AI app

Kit can plug into an AI app that supports MCP, such as Claude (desktop or Claude Code), Cursor
or another MCP client. Then you can just ask the app things like:

- "Rename my bot to Biscuit and make it more sarcastic."
- "Keep its replies shorter, then ask it something to check."
- "Switch it to the trivia host persona and turn on videos."
- "Start the bot and tell me which chat ID to allow."
- "Open Kit's dashboard."
- "Send my settings to Render." (only if you host it there)

The app talks to Kit on your computer. Kit's settings, keys and bot stay on your computer, as
they do with the dashboard.

## Connect it

1. *(Terminal)* In Kit's folder, after the [setup](setup.md), run:

   ```bash
   uv run kitbot mcp --show-config
   ```

   **You should see** a block of settings with this folder's full path in it, and a
   `claude mcp add` command.

2. Add Kit to your app:

   - **Claude Code:** *(Terminal)* run the `claude mcp add kitbot -- ...` line it printed.
   - **Claude desktop app:** *(Claude app)* open **Settings**, then **Developer**, then
     **Edit Config**. Copy the `"kitbot"` entry it printed into `mcpServers` in that file,
     save it, and quit and reopen Claude.
   - **Cursor:** *(Cursor)* open **Settings**, then **MCP**, then **Add new MCP server**, and
     paste the same `"kitbot"` entry.
   - **Any other app:** give it the command and arguments it printed. Kit speaks MCP over
     stdio, which every MCP app supports.

3. *(Your AI app)* Ask: "What's the status of my Kit bot?"

   **You should see** its name, models and abilities, which keys are set (never the keys
   themselves), and whether the bot is running.

If Kit doesn't show up, check that the path it printed is Kit's folder. Moving the folder means
doing step 1 again.

## What the app can do

| Tool | What it does |
| --- | --- |
| `get_status` | Name, models, abilities, chat apps, which keys are set, warnings |
| `get_settings`, `update_settings` | Read every setting, or change several at once |
| `set_name` | Rename the bot (people talk to it by this name) |
| `set_personality` | New instructions, ready-made tones (shorter, sarcasm...), temperature, top P, reply length, or another persona |
| `set_model`, `list_models` | Pick the chat, picture and video models, and how hard it thinks |
| `set_abilities` | Pictures, editing, seeing pictures, videos, web and X search, music links, memory |
| `set_limits` | Daily spending cap and per-person rate limit |
| `allow_chat`, `remove_chat` | Which chats the bot answers in |
| `set_api_key` | Save a key or token to `.env`, after checking it with its service |
| `ask_bot` | Talk to the bot with its saved settings and see its reply, pictures included |
| `start_bot`, `stop_bot`, `restart_bot`, `bot_log` | Run the bot on this computer and read its log |
| `open_dashboard` | Open the [dashboard](setup.md#tune-it-in-the-dashboard) in your browser |
| `ship_to_render`, `render_deploy_status` | Send settings to your Render service (see [hosting](hosting.md)) |
| `write_host_env_file` | Write the variables for any other host |

Every change is checked before it's saved, and a running bot restarts with it.

## Good to know

- **Keys.** If you give the app a key in the chat, it passes through that AI app's service on
  its way to `.env`. To keep a key out of the chat, ask the app to open the dashboard and paste
  it there.
- **Cost.** `ask_bot` costs what a reply in your group chat costs: usually under a cent, more
  for pictures and videos. It counts toward a daily cap of its own, set by your spending cap.
- **One bot at a time.** `start_bot` runs Kit inside the AI app's session, and stops when you
  quit the app. The tools see a Kit you started in a terminal or the dashboard on this computer:
  they won't start a second copy, and they stop that one only if you ask. A copy on a hosting
  service can't be seen from here, so stop it yourself before running Kit on your computer.
- **Pictures** the bot makes in `ask_bot` are saved in `kitbot-images/` in Kit's folder.
