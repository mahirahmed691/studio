"""Always-on: run `studio serve` as a macOS login item (launchd) that restarts if it ever stops.

    ./studio serve --tunnel studio --install      starts now, at every login, and after any crash
    ./studio serve --uninstall                    stops it and removes the login item
    logs: ~/Library/Logs/studio/serve.log

It runs under `caffeinate -is`, so the Mac doesn't go to sleep while it's plugged in (the screen still can).
"""
import os
import platform
import plistlib
import subprocess
import time

LABEL = "com.studio.serve"
PATH_ENV = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


def plist_path(label=LABEL):
    return os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")


def log_path(name="serve"):
    return os.path.expanduser(f"~/Library/Logs/studio/{name}.log")


def serve_plist(root, args, label=LABEL):
    return {
        "Label": label,
        # caffeinate: no idle sleep, and no system sleep on power, for as long as the dashboard runs
        "ProgramArguments": ["/usr/bin/caffeinate", "-is", os.path.join(root, "studio"), "serve", "--no-open", *args],
        "WorkingDirectory": root,
        "RunAtLoad": True,
        "KeepAlive": True,                                    # whatever ends it, launchd starts it again
        "ThrottleInterval": 20,
        "ProcessType": "Standard",                            # renders it starts run at normal speed, not background
        "EnvironmentVariables": {"PATH": PATH_ENV, "STUDIO_PLAIN": "1", "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": log_path(),                        # never a cloud folder: launchd must be able to open it
        "StandardErrorPath": log_path(),
    }


WATCHDOG = "com.studio.watchdog"


def watchdog_plist(root, args, label=WATCHDOG):
    """The uptime watchdog: its own login item, so it can still raise the alarm when the dashboard is down."""
    return {
        "Label": label,
        "ProgramArguments": [os.path.join(root, "studio"), "watchdog", *args],
        "WorkingDirectory": root, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
        "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": PATH_ENV, "STUDIO_PLAIN": "1", "PYTHONUNBUFFERED": "1"},
        "StandardOutPath": log_path("watchdog"), "StandardErrorPath": log_path("watchdog"),
    }


def kickstart(label=LABEL):
    """Restart a running login item now (launchd's own restart: no orphaned processes)."""
    if platform.system() != "Darwin":
        raise RuntimeError("restart needs launchd (macOS)")
    r = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"launchctl kickstart exited {r.returncode}")


def install(root, args, label=LABEL, plist=None):
    if platform.system() != "Darwin":
        raise SystemExit("--install sets up a macOS login item (launchd). On Linux, use a systemd --user service.")
    p = plist_path(label)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.makedirs(os.path.dirname(log_path()), exist_ok=True)
    uid = os.getuid()
    target = f"gui/{uid}/{label}"
    subprocess.run(["launchctl", "bootout", target], capture_output=True)    # replace any old one
    for _ in range(20):                                       # bootout is asynchronous: wait until it's gone
        if subprocess.run(["launchctl", "print", target], capture_output=True).returncode != 0:
            break
        time.sleep(0.25)
    with open(p, "wb") as f:
        plistlib.dump((plist or serve_plist)(root, args, label), f)
    lint = subprocess.run(["plutil", "-lint", p], capture_output=True, text=True)
    if lint.returncode != 0:
        raise SystemExit(f"the login item file is invalid: {lint.stdout.strip()}")
    r = None
    for attempt in range(3):
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", p], capture_output=True, text=True)
        if r.returncode == 0:
            break
        time.sleep(1.0 + attempt)
    if r.returncode != 0:
        raise SystemExit(f"launchctl bootstrap failed: {r.stderr.strip() or r.returncode}\n"
                         f"  details: launchctl print {target}   ·   log: {log_path()}")
    return p


def uninstall(label=LABEL):
    p = plist_path(label)
    if platform.system() == "Darwin":
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
    if os.path.exists(p):
        os.remove(p)
        return p
    return None


def running(label=LABEL):
    if platform.system() != "Darwin":
        return False
    r = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True)
    return r.returncode == 0 and "state = running" in r.stdout
