# Security

## Secrets

- Bot tokens and API keys belong in each bot's `.env` file, which git ignores. Never put them in
  `bots.json`, code, or issues.
- The web panel is off until you press **Open web page** or set a password. The button signs your browser in
  with a link that works once, within a minute. The panel listens on 127.0.0.1 only; don't forward its port to the
  internet. `.web_panel.json` holds a password hash and `.amp_login.json` the AMP login in plain text. Git
  ignores both, and `setup_web_panel.py` makes them readable by your Windows user only.
- The Discord alert webhook URL is stored in `.ui_settings.json`, which git also ignores. Anyone with
  that URL can post to your channel.
- If a secret was ever committed or shared, **revoke it** at the provider (for Discord: Developer
  Portal → your app → *Bot* → *Reset Token*; for a webhook: delete it and create a new one). Removing
  it from git history is not enough.

## What the panel does with your system

- Runs the programs you configure, with your user account's permissions. Only add bots you trust.
- `.ps1` bots are started with `-ExecutionPolicy Bypass` for that one process.
- *Start with Windows* writes a single value under `HKCU\...\CurrentVersion\Run`; turning it off
  removes it.
- The only network traffic from the panel itself is the optional Discord webhook alert.

## Reporting a vulnerability

Please report security problems privately using GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
on this repository (*Security* tab → *Report a vulnerability*) rather than in a public issue.
