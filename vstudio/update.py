"""`studio update`: pull the latest version safely, with automatic rollback.

  ./studio update            fetch → fast-forward → reinstall → smoke tests; failure rolls back
  ./studio update --check    show what's new without changing anything
  ./studio update --rollback go back to the version before the last update

Your own brand edits survive (git --autostash / --keep). The previous commit is kept in .studio/previous.
"""
import os
import subprocess
import sys

from . import ui

SMOKE = ["tests.test_v13", "tests.test_studio.ConfigTests", "tests.test_studio.CaptionTests"]


def _git(root, *args, check=True):
    p = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {(p.stderr or p.stdout).strip()}")
    return p.stdout.strip()


def _state(root):
    return os.path.join(root, ".studio", "previous")


def _smoke(root):
    env = dict(os.environ, PYTHONPATH=root, STUDIO_ROOT=root, STUDIO_PLAIN="1")
    p = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "-q", *SMOKE], cwd=root, env=env,
                       capture_output=True, text=True, timeout=600)
    return p.returncode == 0, (p.stderr or p.stdout).strip().splitlines()[-3:]


def _reinstall(root):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", root], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run(root, check=False, rollback=False):
    if not os.path.isdir(os.path.join(root, ".git")):
        ui.error("this copy isn't a git clone — install with: git clone … && ./install.sh")
        return 1
    if rollback:
        prev = ""
        if os.path.exists(_state(root)):
            with open(_state(root)) as f:
                prev = f.read().strip()
        if not prev:
            ui.error("no previous version recorded yet")
            return 1
        _git(root, "reset", "--keep", prev)
        _reinstall(root)
        ui.step("rolled back", f"now at {_git(root, 'log', '-1', '--format=%h %s')}")
        return 0
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    with ui.status("checking GitHub…"):
        _git(root, "fetch", "--tags", "--quiet")
    upstream = f"origin/{branch}"
    behind = _git(root, "log", "--oneline", f"HEAD..{upstream}", check=False)
    if not behind:
        ui.step("up to date", _git(root, "log", "-1", "--format=%h %s"))
        return 0
    ui.note(f"{len(behind.splitlines())} update(s) on {branch}", behind.splitlines()[:15])
    if check:
        return 0
    head = _git(root, "rev-parse", "HEAD")
    with ui.status("updating…"):
        _git(root, "pull", "--ff-only", "--autostash", "--quiet")
        _reinstall(root)
        good, tail = _smoke(root)
    if not good:
        _git(root, "reset", "--keep", head)
        _reinstall(root)
        ui.error("the new version failed its checks on this Mac — rolled back, nothing changed")
        for line in tail:
            ui.info(line)
        return 1
    os.makedirs(os.path.dirname(_state(root)), exist_ok=True)
    with open(_state(root), "w") as f:                    # only a good update moves the rollback point
        f.write(head + "\n")
    ui.step("updated", _git(root, "log", "-1", "--format=%h %s") + "  ·  undo: ./studio update --rollback")
    restart_services()
    return 0


def restart_services():
    """An always-on dashboard keeps serving the old code until it restarts. Restart it now, unless a render is
    running (that would cut it off): then say how to restart it once the render is done."""
    import glob
    import json
    import subprocess
    from . import service
    if not service.running():
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    busy = False
    for jp in glob.glob(os.path.join(root, ".studio", "jobs", "*", "job.json")):
        try:
            busy = busy or json.load(open(jp)).get("state") == "running"
        except (OSError, ValueError):
            pass
    cmd = f"launchctl kickstart -k gui/{os.getuid()}/{service.LABEL}"
    if busy:
        ui.warn(f"a render is running, so the always-on dashboard keeps the old version for now: when it's done, run {cmd}")
        return
    subprocess.run(cmd.split(), capture_output=True)
    ui.step("dashboard", "restarted on the new version (always-on)")
