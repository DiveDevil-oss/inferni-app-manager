"""Git updates against a throwaway local bare repo (no network)."""
import json
import shutil
import subprocess
import sys
import textwrap

import pytest

from conftest import SDK_LOOP_BOT
from manager import git_update
from manager.process_manager import BotSpec, UpdateConfig

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

def bot_code(version):
    return textwrap.dedent(SDK_LOOP_BOT).replace('bot="running"', f'bot="running", version={version}')


GITIGNORE = ".env\ndashboard_data/\nbot.log\nstatus.json\n.stop_request\n.venv/\n"


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "test@example.invalid")


class Repos:
    """origin.git (bare) <- dev (where 'you' push from) and app (the clone the panel runs)."""

    def __init__(self, project):
        self.project = project
        base = project.path
        self.origin = base / "origin.git"
        self.dev = base / "dev"
        git(base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(base, "clone", "-q", str(self.origin), str(self.dev))
        git(self.dev, "switch", "-q", "-c", "main")
        self.commit({"main.py": bot_code(1),
                     ".gitignore": GITIGNORE}, "v1")
        self.app = base / "bots" / "app"
        self.app.parent.mkdir(parents=True, exist_ok=True)
        git(base, "clone", "-q", "-b", "main", str(self.origin), str(self.app))

        specs = project.pm.load_specs(project.registry)
        specs["app"] = BotSpec(name="app", working_dir="bots/app", entry="main.py",
                               update=UpdateConfig(git=True, branch="main"))
        project.pm.save_specs(project.registry, specs)
        project.pm.load_specs(project.registry)

    def commit(self, files, msg, push=True):
        for rel, text in files.items():
            p = self.dev / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "-m", msg)
        if push:
            git(self.dev, "push", "-q", "origin", "main")

    def head(self):
        return git(self.app, "rev-parse", "HEAD")

    def status_version(self):
        status = self.app / "status.json"
        try:
            return json.loads(status.read_text()).get("version")
        except (OSError, ValueError):
            return None


@pytest.fixture
def repos(project):
    return Repos(project)


def test_update_config_round_trip():
    spec = BotSpec.from_json("a", {"entry": "main.py",
                                   "update": {"git": True, "branch": "dev", "auto_check_min": 15}})
    assert spec.update == UpdateConfig(git=True, branch="dev", auto_check_min=15)
    assert spec.to_json()["update"]["branch"] == "dev"
    assert "update" not in BotSpec.from_json("b", {"entry": "main.py"}).to_json()


def test_check_up_to_date_then_behind(repos):
    cfg = repos.project.pm.runtime["app"].spec.update
    res = git_update.check(repos.app, cfg)
    assert res.ok and res.behind == 0 and res.message == "Up to date"
    repos.commit({"notes.txt": "x"}, "v2")
    res = git_update.check(repos.app, cfg)
    assert res.can_update and res.behind == 1


def test_update_restarts_running_app_with_new_code(repos):
    pm, project = repos.project.pm, repos.project
    (repos.app / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    (repos.app / "dashboard_data").mkdir()
    (repos.app / "dashboard_data" / "db.json").write_text("{}", encoding="utf-8")
    assert pm.start("app")[0]
    assert project.wait_for(lambda: repos.status_version() == 1)

    repos.commit({"main.py": bot_code(2)}, "v2")
    ok, msg = git_update.update_app(pm, "app")
    assert ok, msg
    assert repos.head() == git(repos.dev, "rev-parse", "HEAD")
    assert pm.runtime["app"].is_running()
    assert project.wait_for(lambda: repos.status_version() == 2)
    assert "updated" in project.kinds("app")
    # git-ignored local files are untouched
    assert (repos.app / ".env").read_text(encoding="utf-8") == "SECRET=keep-me\n"
    assert (repos.app / "dashboard_data" / "db.json").read_text(encoding="utf-8") == "{}"


def test_stopped_app_stays_stopped_after_update(repos):
    repos.commit({"notes.txt": "x"}, "v2")
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert ok, msg
    assert not repos.project.pm.runtime["app"].is_running()


def test_refuses_local_changes(repos):
    pm = repos.project.pm
    assert pm.start("app")[0]
    (repos.app / ".gitignore").write_text("# my local edit\n", encoding="utf-8")
    repos.commit({"notes.txt": "x"}, "v2")
    before = repos.head()
    ok, msg = git_update.update_app(pm, "app")
    assert not ok and "local changes" in msg
    assert repos.head() == before
    assert (repos.app / ".gitignore").read_text(encoding="utf-8") == "# my local edit\n"
    assert pm.runtime["app"].is_running(), "a refused update must not stop the app"
    repos.project.wait_for(lambda: True, timeout=0.2)
    assert "error" in repos.project.kinds("app")


def test_refuses_non_fast_forward(repos):
    git(repos.app, "commit", "-q", "--allow-empty", "-m", "local only")
    repos.commit({"notes.txt": "x"}, "v2")
    before = repos.head()
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert not ok and "fast-forward" in msg
    assert repos.head() == before


def test_refuses_detached_head(repos):
    git(repos.app, "checkout", "-q", "--detach")
    repos.commit({"notes.txt": "x"}, "v2")
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert not ok and "Detached HEAD" in msg


def test_refuses_other_branch(repos):
    git(repos.app, "switch", "-q", "-c", "experiment")
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert not ok and "experiment" in msg


def test_refuses_to_overwrite_ignored_file(repos):
    (repos.app / "dashboard_data").mkdir()
    (repos.app / "dashboard_data" / "db.json").write_text("precious", encoding="utf-8")
    # Upstream starts tracking a file at that path (force-added past .gitignore).
    (repos.dev / "dashboard_data").mkdir()
    (repos.dev / "dashboard_data" / "db.json").write_text("{}", encoding="utf-8")
    git(repos.dev, "add", "-f", "dashboard_data/db.json")
    repos.commit({}, "track db")
    before = repos.head()
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert not ok and "dashboard_data/db.json" in msg
    assert repos.head() == before
    assert (repos.app / "dashboard_data" / "db.json").read_text(encoding="utf-8") == "precious"


def test_requirements_change_without_venv_leaves_app_stopped(repos):
    pm = repos.project.pm
    assert pm.start("app")[0]
    repos.commit({"requirements.txt": "# nothing yet\n"}, "add requirements")
    ok, msg = git_update.update_app(pm, "app")
    assert not ok and "no .venv" in msg
    assert repos.head() == git(repos.dev, "rev-parse", "HEAD")  # code was updated
    assert not pm.runtime["app"].is_running()


def test_requirements_change_installs_into_app_venv(repos):
    subprocess.run([sys.executable, "-m", "venv", str(repos.app / ".venv")], check=True)
    repos.commit({"requirements.txt": "# no packages, pip still runs\n"}, "add requirements")
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert ok, msg
    assert "Reinstalled requirements.txt into .venv" in msg


def test_unchanged_requirements_skip_pip(repos, monkeypatch):
    repos.commit({"requirements.txt": "# a\n"}, "add requirements")
    git(repos.app, "pull", "-q", "--ff-only")
    repos.commit({"notes.txt": "x"}, "v3")
    called = []
    monkeypatch.setattr(git_update, "install_requirements", lambda wdir: called.append(wdir) or (True, ""))
    ok, msg = git_update.update_app(repos.project.pm, "app")
    assert ok, msg
    assert called == []
