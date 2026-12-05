"""Discord bot template with /ping and /uptime slash commands.

1. Put your token in this folder's .env file:  DISCORD_TOKEN=...
   (in the panel: select the bot → Settings tab → Environment)
2. Invite the bot to a server with the "applications.commands" and "bot" scopes.
3. Press Start. Slash commands can take a minute to appear the first time.

The Health tab shows the connection state, latency and server count.
"""
import asyncio
import sys
import time
from pathlib import Path

import discord
from discord import app_commands

try:
    from inferni_sdk import InferniApp
except ImportError:  # running directly (not from the panel): find the SDK in the project
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
    from inferni_sdk import InferniApp

# discord.py runs an asyncio loop, so don't interrupt the main thread on stop:
# close the client from an on_stop callback instead (see below).
suite = InferniApp(interrupt_main=False)


class Bot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.started = time.time()

    async def setup_hook(self) -> None:
        loop = asyncio.get_running_loop()
        # Panel pressed Stop -> close the connection cleanly (called from another thread).
        suite.on_stop(lambda: loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.close())))
        if suite.should_stop:  # Stop was pressed while we were still logging in
            await self.close()
            return
        self.loop.create_task(self.report_health())
        await self.tree.sync()

    async def report_health(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            suite.status(
                discord="connected" if self.is_ready() and not self.is_closed() else "connecting",
                latency_ms=None if self.latency != self.latency else round(self.latency * 1000),  # NaN check
                guilds=len(self.guilds),
            )
            await asyncio.sleep(10)

    async def on_ready(self) -> None:
        suite.log.info("logged in as %s (in %d servers)", self.user, len(self.guilds))
        suite.status(bot="running", discord="connected", user=str(self.user), guilds=len(self.guilds))

    async def on_disconnect(self) -> None:
        suite.status(discord="disconnected")

    async def on_resumed(self) -> None:
        suite.status(discord="connected")


client = Bot()


@client.tree.command(name="ping", description="Check that the bot is alive")
async def ping(interaction: discord.Interaction) -> None:
    await interaction.response.send_message(f"Pong! {round(client.latency * 1000)} ms")


@client.tree.command(name="uptime", description="How long the bot has been running")
async def uptime(interaction: discord.Interaction) -> None:
    secs = int(time.time() - client.started)
    await interaction.response.send_message(f"Up for {secs // 3600}h {secs % 3600 // 60}m {secs % 60}s")


def main() -> None:
    with suite:
        token = suite.env("DISCORD_TOKEN", required=True)
        suite.status(discord="connecting")
        try:
            client.run(token, log_handler=None)  # log_handler=None: use the suite's log format
        except discord.LoginFailure:
            suite.log.error("Discord rejected the token. Check DISCORD_TOKEN in .env.")
            suite.set_error("invalid DISCORD_TOKEN")
            raise SystemExit(2)


if __name__ == "__main__":
    main()
