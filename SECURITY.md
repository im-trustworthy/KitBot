# Security

## Reporting a vulnerability

Please report security problems privately, through GitHub's private vulnerability reporting:
open the repository's **Security** tab and choose **Report a vulnerability**. Don't open a public
issue for a security problem.

Include what you found, how to reproduce it, and what an attacker could do with it. You should
hear back within a week.

## Supported versions

Fixes go into the latest release only.

## Running Kit safely

- Keep API keys and bot tokens in `.env` or your host's secret store. Never commit them.
- List the chats Kit may answer in with `KITBOT_ALLOWED_CHATS`. Avoid `*` unless the daily
  spend cap is tight.
- Keep the daily spend cap (`limits.daily_spend_usd`) and set a usage limit in your provider's
  console too.
- For GroupMe, use a long random `GROUPME_CALLBACK_SECRET` (at least 16 characters; Kit refuses
  shorter ones). GroupMe does not sign its callbacks, so the secret path is the only thing that
  stops strangers from posting fake messages.
- `GROUPME_ACCESS_TOKEN` is your personal GroupMe token. Only set it if you want image replies
  on GroupMe, and treat it like a password.
- Leave `logging.log_content` off in production.
