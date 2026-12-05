"""Demo 'RAG' bot: simulates a retrieval service with varying query latency."""
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    from inferni_sdk import InferniApp
except ImportError:  # running directly (not from the panel): find the SDK in the project
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
    from inferni_sdk import InferniApp


def main() -> None:
    with InferniApp() as bot:
        bot.status(rag={"state": "loading"}, llm="loading")
        if not bot.sleep(4):  # pretend to load an index
            return

        docs, chunks, hit_rate = 12000, 180000, 0.78
        bot.status(bot="running", llm="ready")
        while True:
            latency = random.randint(120, 650)
            if not bot.sleep(latency / 1000):
                break
            state = "degraded" if latency > 500 else "ready"
            bot.status(rag={
                "state": state,
                "documents": docs,
                "chunks": chunks,
                "last_query_ms": latency,
                "last_ingest": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "hit_rate": hit_rate,
            })
            (bot.log.warning if state == "degraded" else bot.log.info)("[RAG] %s %dms", state, latency)


if __name__ == "__main__":
    main()
