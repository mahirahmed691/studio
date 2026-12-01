"""`./studio setup`: every optional piece in one list — what it adds, what it costs on disk, whether it's in,
and whether it fits this Mac — then `./studio setup <name>` installs one, after checking there's room."""
import os
import shutil

from .util import ram_gb


def _free_gb(root):
    try:
        return shutil.disk_usage(root).free / 1e9
    except OSError:
        return 0.0


def items(root):
    from . import gemini, generate, mlenv, productcut, subject, vfx
    from .llm import Ollama
    vs = vfx.status(root)
    shared = bool(mlenv.python_for(root, "mlx_vlm") or mlenv.python_for(root, "fastvideo"))
    try:
        ol = Ollama(root)
        vision = ol.up() and ol.has("qwen3-vl:4b-instruct")
        ollama_up = ol.up()
    except Exception:                                        # noqa: BLE001
        vision, ollama_up = False, False
    ram = ram_gb()
    gem = gemini.enabled(root)
    return [
        {"name": "voice", "what": "AI voiceover (Kokoro)", "gb": 1.1, "done": os.path.isfile(os.path.join(root, ".venv-tts", "bin", "python")),
         "cmd": ["./install.sh", "--voice"]},
        {"name": "vfx", "what": "depth camera moves, words behind the subject, cut-outs, AI slow-mo", "gb": 0.5,
         "done": bool(vs["depth_model"] and subject.pick_model(root) and vs["rife"]), "cmd": ["./install.sh", "--vfx"]},
        {"name": "gemini", "what": "Gemini watches footage, edits and writes (free key)", "gb": 0.0, "done": gem,
         "cmd": ["./studio", "ai", "setup"]},
        {"name": "vision", "what": "local vision model: customers' renders, and the backup when Gemini is down",
         "gb": 3.3, "done": vision, "optional": gem, "cmd": ["ollama", "pull", "qwen3-vl:4b-instruct"],
         "blocked": "" if ollama_up else "open the Ollama app first"},
        {"name": "sam", "what": "SAM 3: finds the named product in busy photos", "gb": 1.2 if shared else 2.2,
         "done": productcut.sam_ready(root), "cmd": ["./setup-ml.sh", "sam"]},
        {"name": "gen", "what": "FastMetal 1.3B: scene backgrounds from a prompt (480p)", "gb": 15.0 if shared else 16.0,
         "done": generate.installed(root, "fastmetal-1.3b"), "cmd": ["./setup-ml.sh", "gen"]},
        {"name": "gen5b", "what": "FastMetal 5B: 720p scene backgrounds", "gb": 20.0 if shared else 21.0,
         "done": generate.installed(root, "fastmetal-5b"), "cmd": ["./setup-ml.sh", "gen5b"],
         "blocked": "" if (not ram or ram >= 15.5) else f"needs a 16 GB Mac (this one has {ram * 1e9 / 2 ** 30:.0f} GB)"},
    ]


def status(root):
    free = _free_gb(root)
    out = []
    for it in items(root):
        if it["done"]:
            st = "installed"
        elif it.get("blocked"):
            st = it["blocked"]
        elif it["gb"] + 2 > free:
            st = f"won't fit: needs ~{it['gb'] + 2:.0f} GB free, {free:.1f} GB now"
        else:
            st = "ready to install" + (" (optional: Gemini covers your own renders)" if it.get("optional") else "")
        out.append(dict(it, status=st, fits=it["done"] or (not it.get("blocked") and it["gb"] + 2 <= free)))
    return {"free_gb": round(free, 1), "items": out}
