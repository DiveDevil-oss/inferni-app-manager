import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from manager.process_manager import BotSpec, ProcessManager  # noqa: E402


class Project:
    """A throwaway project folder with its own bots.json and the real SDK."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.registry = path / "bots.json"
        self.registry.write_text("{}", encoding="utf-8")
        self.pm = ProcessManager(path, sdk_dir=ROOT / "sdk")
        self.events = []

    def add_bot(self, name: str, code: str, **spec_kwargs) -> BotSpec:
        folder = self.path / "bots" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "main.py").write_text(textwrap.dedent(code), encoding="utf-8")
        specs = self.pm.load_specs(self.registry)
        specs[name] = BotSpec(name=name, working_dir=f"bots/{name}", entry="main.py", **spec_kwargs)
        self.pm.save_specs(self.registry, specs)
        self.pm.load_specs(self.registry)
        return specs[name]

    def bot_dir(self, name: str) -> Path:
        return self.path / "bots" / name

    def wait_for(self, condition, timeout: float = 15.0) -> bool:
        """Run the manager's tick loop until condition() is true."""
        end = time.time() + timeout
        while time.time() < end:
            self.events += self.pm.tick()
            if condition():
                return True
            time.sleep(0.1)
        return False

    def state(self, name: str) -> str:
        return str(self.pm.status(name)["state"])

    def kinds(self, name: str):
        return [e.kind for e in self.events if e.bot == name]


@pytest.fixture
def project(tmp_path):
    p = Project(tmp_path)
    yield p
    p.pm.stop_all(wait=True)


SDK_LOOP_BOT = """
    from inferni_sdk import InferniApp
    with InferniApp() as bot:
        bot.status(bot="running")
        n = 0
        while bot.sleep(0.2):
            n += 1
            bot.status(n=n)
"""
