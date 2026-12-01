"""Your own address for the dashboard, e.g. https://studio.prolificdigitaltech.co.uk — set up once:

    ./studio tunnel setup studio.prolificdigitaltech.co.uk
    ./studio serve --tunnel --install          # always on, at that address

Needs the domain's DNS on Cloudflare (free). Steps it runs: cloudflared login (a browser opens: pick the domain),
create a tunnel called "studio" (or reuse it), point the hostname at it, and save it in studio.toml [tunnel].
"""
import json
import os
import re
import subprocess

HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


def configured(root):
    from .llm import section
    t = section(root, "tunnel")
    return {"name": str(t.get("name") or ""), "hostname": str(t.get("hostname") or "")}


def _cf():
    from .server import _cloudflared
    cf = _cloudflared()
    if not cf:
        raise RuntimeError("cloudflared isn't installed: brew install cloudflared")
    return cf


def _run(args, check=True, timeout=120):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1] if (p.stderr or p.stdout).strip() else f"exit {p.returncode}")
    return p


def setup(root, hostname, name="studio", say=print):
    hostname = hostname.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not HOST.match(hostname):
        raise RuntimeError(f"{hostname!r} doesn't look like a hostname (e.g. studio.yourdomain.co.uk)")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", name):
        raise RuntimeError("tunnel names are lowercase letters, numbers and -")
    cf = _cf()
    cert = os.path.expanduser("~/.cloudflared/cert.pem")
    if not os.path.exists(cert):
        say("a browser window opens: sign in to Cloudflare and pick the domain (" + hostname.split(".", 1)[1] + ")")
        p = subprocess.run([cf, "tunnel", "login"])            # interactive, on purpose
        if p.returncode != 0 or not os.path.exists(cert):
            raise RuntimeError("Cloudflare sign-in didn't finish. If the domain isn't in your list, its DNS isn't on "
                               "Cloudflare yet: add the site at dash.cloudflare.com and switch the nameservers first")
    tunnels = json.loads(_run([cf, "tunnel", "list", "--output", "json"]).stdout or "null") or []   # a new account prints "null"
    t = next((x for x in tunnels if x.get("name") == name), None)          # the list leaves out deleted tunnels
    if t:
        say(f"using your existing tunnel '{name}' ({t['id'][:8]}…)")
    else:
        out = _run([cf, "tunnel", "create", name]).stdout + ""
        m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", out)
        say(f"created tunnel '{name}'" + (f" ({m.group(1)[:8]}…)" if m else ""))
    _run([cf, "tunnel", "route", "dns", "--overwrite-dns", name, hostname])
    say(f"{hostname} now points at the tunnel")
    from .storage import _write_setting
    _write_setting(root, "tunnel", "name", name)
    _write_setting(root, "tunnel", "hostname", hostname)
    return {"name": name, "hostname": hostname, "url": f"https://{hostname}"}


def last_status(log):
    """The newest thing the always-on dashboard's log says about the tunnel (connected / dropped / an error)."""
    try:
        with open(log, errors="replace") as f:
            f.seek(max(0, os.path.getsize(log) - 200_000))
            lines = f.read().splitlines()
    except OSError:
        return ""
    keys = ("tunnel connected", "tunnel dropped", "tunnel can't start", "cloudflared:", "live link")
    for line in reversed(lines):
        clean = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if any(k in clean for k in keys):
            return clean[:160]
    return ""
