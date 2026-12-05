"""A minimal bot. Replace the loop body with your own work."""
import sys
from pathlib import Path

try:
    from inferni_sdk import InferniApp
except ImportError:  # running directly (not from the panel): find the SDK in the project
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
    from inferni_sdk import InferniApp


def main() -> None:
    with InferniApp() as bot:
        interval = float(bot.env("INTERVAL_SEC", "5"))
        bot.status(bot="running", jobs_done=0)

        jobs = 0
        while bot.sleep(interval):  # ends when the panel presses Stop
            jobs += 1
            bot.log.info("job %d done", jobs)
            bot.status(jobs_done=jobs)


if __name__ == "__main__":
    main()
