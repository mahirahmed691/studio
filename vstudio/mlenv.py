"""The Mac AI models' Python environment.

SAM 3 (mlx-vlm) and FastMetal (FastVideo) share one environment, .venv-ml, so MLX, transformers, numpy and
friends are installed once (about 1 GB saved). If installing one would change package versions the other relies
on, setup-ml.sh gives it its own environment instead (.venv-sam / .venv-gen, also where older installs live).
"""
import glob
import os

SHARED = ".venv-ml"
OWN = {"mlx_vlm": ".venv-sam", "fastvideo": ".venv-gen"}


def _has(env_dir, package):
    return bool(glob.glob(os.path.join(env_dir, "lib", "python3*", "site-packages", package)))


def python_for(root, package):
    """The python that has `package` (mlx_vlm or fastvideo): the shared env first, then its own. '' if none."""
    for env in (SHARED, OWN.get(package, "")):
        if not env:
            continue
        d = os.path.join(root, env)
        py = os.path.join(d, "bin", "python")
        if os.path.isfile(py) and _has(d, package):
            return py
    return ""


def envs(root):
    """Which ML environments exist and their sizes (bytes), for setup and clean-up."""
    out = {}
    for env in (SHARED, *OWN.values()):
        d = os.path.join(root, env)
        if os.path.isdir(d):
            n = 0
            for dp, _, fs in os.walk(d):
                for f in fs:
                    try:
                        n += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
            out[env] = n
    return out
