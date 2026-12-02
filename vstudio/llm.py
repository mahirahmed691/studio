"""Local LLM + vision via Ollama. Settings: studio.toml [ollama], else a MoneyPrinterTurbo config.toml, else defaults."""
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request

try:
    import tomllib
except ImportError:          # Python < 3.11
    tomllib = None


class LLMUnavailable(Exception):
    pass


def settings(root):
    """{'base_url', 'model', 'vision_model'} from studio.toml [ollama] — or, for old installs,
    MoneyPrinterTurbo's config.toml [app] ollama_* keys. Missing file → {} (defaults apply)."""
    if not tomllib:
        return {}
    st = os.path.join(root, "studio.toml")
    if os.path.exists(st):
        try:
            with open(st, "rb") as f:
                got = dict(tomllib.load(f).get("ollama", {}))
            if got:                                             # a studio.toml with only other sections ([storage],
                return got                                      # [render]…) must not hide config.toml's model settings
        except Exception:
            return {}
    cfg = os.path.join(root, "config.toml")
    if os.path.exists(cfg):
        try:
            with open(cfg, "rb") as f:
                app = tomllib.load(f).get("app", {})
            return {"base_url": app.get("ollama_base_url"), "model": app.get("ollama_model_name")}
        except Exception:
            return {}
    return {}


def toml_error(root):
    """Why studio.toml can't be read ("" when it's fine or absent). A broken file would otherwise read as empty and
    quietly drop every setting in it — the tunnel, the script model, everything."""
    st = os.path.join(root, "studio.toml")
    if not tomllib or not os.path.exists(st):
        return ""
    try:
        with open(st, "rb") as f:
            tomllib.load(f)
        return ""
    except Exception as e:                                   # noqa: BLE001
        return f"studio.toml can't be read: {e}"


def section(root, name):
    """Any [section] of studio.toml as a dict ({} when missing or unreadable — see toml_error)."""
    st = os.path.join(root, "studio.toml")
    if not tomllib or not os.path.exists(st):
        return {}
    try:
        with open(st, "rb") as f:
            return dict(tomllib.load(f).get(name, {}))
    except Exception:
        return {}


class Ollama:
    def __init__(self, root):
        self.base, self.model = "http://localhost:11434/v1", ""
        self.settings = settings(root)
        self.base = (self.settings.get("base_url") or self.base).rstrip("/")
        self.model = self.settings.get("model") or ""
        self.base = os.environ.get("STUDIO_OLLAMA_URL", self.base).rstrip("/")
        self.model = os.environ.get("STUDIO_LLM_MODEL", self.model or "qwen2.5:7b")
        self.native = re.sub(r"/v1$", "", self.base)
        self._tags = None
        self.wanted, self._resolved = self.model, False

    def resolve(self):
        """The script model to use: the configured one, or, when it isn't installed, another size of the same model
        that is (qwen2.5:7b removed for qwen2.5:3b on a small disk keeps working). Smallest-first is not assumed:
        the largest installed sibling wins, it writes the best scripts."""
        if not self._resolved:
            self._resolved = True
            names = self.models()
            if names and not self.has(self.model):
                fam = self.model.split(":")[0]
                alt = [n for n in names if n.split(":")[0] == fam]
                if alt:
                    size = lambda n: float((re.search(r":(\d+(?:\.\d+)?)b", n) or [0, 0])[1])   # noqa: E731
                    self.model = max(alt, key=size)
        return self.model

    # ---- availability
    def models(self):
        if self._tags is None:
            try:
                d = json.load(urllib.request.urlopen(self.native + "/api/tags", timeout=5))
                self._tags = [m.get("name", "") for m in d.get("models", [])]
            except Exception:
                self._tags = []
        return self._tags

    def up(self):
        try:
            urllib.request.urlopen(self.base + "/models", timeout=5)
            return True
        except Exception:
            return False

    def has(self, model):
        names = self.models()
        return any(n == model or n == model + ":latest" or n.split(":")[0] == model for n in names)

    # ---- text
    def chat(self, system, user, temperature=0.8, timeout=240):
        self.resolve()
        body = {"model": self.model, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        req = urllib.request.Request(self.base + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            txt = json.load(urllib.request.urlopen(req, timeout=timeout))["choices"][0]["message"]["content"]
        except (urllib.error.URLError, KeyError, TimeoutError) as e:
            raise LLMUnavailable(f"LLM call failed ({self.model} at {self.base}): {e}")
        return re.sub(r"(?is)<think>.*?</think>", "", txt).strip()

    def unload(self):
        """Ask Ollama to drop every loaded model from memory now (keep_alive=0). On an 8 GB Mac this frees
        ~5 GB before the picture work starts; the next AI call just loads it again."""
        freed = []
        try:
            ps = json.load(urllib.request.urlopen(self.native + "/api/ps", timeout=3)).get("models", [])
        except Exception:                                    # noqa: BLE001 — Ollama off: nothing to free
            return freed
        for m in ps:
            name = m.get("name") or m.get("model")
            try:
                req = urllib.request.Request(self.native + "/api/generate", data=json.dumps(
                    {"model": name, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10).read()
                freed.append(name)
            except Exception:                                # noqa: BLE001
                pass
        return freed

    def chat_json(self, system, user, temperature=0.3):
        txt = self.chat(system + "\nRespond with a single JSON object and nothing else.", user, temperature)
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            raise LLMUnavailable("LLM didn't return JSON")
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise LLMUnavailable(f"bad JSON from LLM: {e}")

    # ---- vision
    def describe_image(self, model, jpeg_bytes, prompt, timeout=180):
        body = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.2},
                "images": [base64.b64encode(jpeg_bytes).decode()]}
        req = urllib.request.Request(self.native + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            txt = json.load(urllib.request.urlopen(req, timeout=timeout)).get("response", "")
            return re.sub(r"(?is)<think>.*?</think>", "", txt).strip()
        except Exception as e:
            raise LLMUnavailable(f"vision call failed ({model}): {e}")


def clean_script(txt):
    txt = re.sub(r"(?im)^\s*(voiceover|script|hook|cta|line \d+)\s*[:\-]\s*", "", txt)
    txt = re.sub(r"[*#_`\"“”]", "", txt)          # [[labels]] survive
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    return "\n".join(lines)


VISION_PROMPT = ("You are helping a video editor. Describe this frame from a product video in ONE short line "
                 "(max 18 words): the subject, the action, the framing (macro / close-up / medium / wide) "
                 "and the light. No preamble.")


def frame_jpeg(path, t, kind):
    args = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    if kind == "video":
        args += ["-ss", f"{max(0.0, t):.3f}"]
    args += ["-i", path, "-frames:v", "1", "-vf", "scale=512:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "4", "-"]
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True).stdout
