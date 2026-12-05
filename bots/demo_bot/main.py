"""Demo bot: ticks once a second and reports its status to the panel."""
import sys
from pathlib import Path

try:
    from inferni_sdk import InferniApp
except ImportError:  # running directly (not from the panel): find the SDK in the project
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
    from inferni_sdk import InferniApp


def main() -> None:
    with InferniApp() as bot:
        bot.status(bot="running", discord="offline", rag="offline", llm="offline")
        tick = 0
        while bot.sleep(1.0):
            tick += 1
            bot.log.info("tick %d", tick)
            bot.status(ticks=tick)


if __name__ == "__main__":
    main()
