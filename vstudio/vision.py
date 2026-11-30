"""One-line description per clip from a local vision model (cached), used to match shots to script lines."""
import os

from .analyze import best_window
from .llm import VISION_PROMPT, LLMUnavailable, frame_jpeg
from .util import file_key, warn


def pick_model(llm, model):
    """The configured vision model, or another installed one of a known vision family; None if none."""
    if not llm.up():
        return None
    if llm.has(model):
        return model
    family = model.split(":")[0]
    return next((m for m in llm.models() if m.split(":")[0] == family), None) or \
        next((m for m in llm.models() if m.split(":")[0] in ("qwen2.5vl", "qwen3-vl", "llava", "llava-llama3", "minicpm-v")), None)


def describe_all(clips, llm, model, cache_dir, log):
    if not llm.up():
        warn("Ollama isn't running — shot matching falls back to quality order")
        return False
    if not llm.has(model):
        family = model.split(":")[0]
        alt = next((m for m in llm.models() if m.split(":")[0] == family), None) or \
            next((m for m in llm.models() if m.split(":")[0] in ("qwen2.5vl", "qwen3-vl", "llava", "llava-llama3", "minicpm-v")), None)
        if not alt:
            warn(f"vision model {model} not installed — run: ollama pull {model}   (falling back to quality order)")
            return False
        from . import ui
        ui.step("vision", f"{model} isn't installed — using {alt}")
        model = alt
    todo = []
    for c in clips:
        cp = os.path.join(cache_dir, file_key(c.path, model) + ".txt")
        if os.path.exists(cp):
            c.description = open(cp, encoding="utf-8").read().strip()
        else:
            todo.append((c, cp))
    if todo:
        from . import ui
        ui.step("vision", f"describing {len(todo)} new clip(s) with {model} · cached after this")
    from . import ui
    with ui.progress(f"describing clips with {model}", len(todo)) as advance:
        _describe(todo, llm, model, log, advance)
    return any(c.description for c in clips)


def _describe(todo, llm, model, log, advance):
    for c, cp in todo:
        advance(f"looking at {c.name}")
        t = best_window(c, min(2.0, c.duration), 0.3, 0.2) + 0.8 if c.kind == "video" else 0
        try:
            d = llm.describe_image(model, frame_jpeg(c.path, t, c.kind), VISION_PROMPT)
        except LLMUnavailable as e:
            warn(f"{c.name}: {e}")
            continue
        d = " ".join(d.split())[:200]
        c.description = d
        open(cp, "w", encoding="utf-8").write(d)
        log.write(f"vision {c.name}: {d}")
