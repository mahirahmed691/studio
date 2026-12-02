"""Terminal UI: Rich when it's available and we're on a terminal, plain text otherwise (logs, CI, pipes).

Everything user-facing goes through here, so the look stays consistent.
"""
import contextlib
import os
import sys

try:
    from rich.console import Console
    from rich.markup import escape
    from rich.panel import Panel
    from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
    from rich.table import Table
    from rich import box
    RICH = True
except ImportError:                                    # pip vendors a copy of rich; good enough for colour + tables
    try:
        from pip._vendor.rich.console import Console
        from pip._vendor.rich.markup import escape
        from pip._vendor.rich.panel import Panel
        from pip._vendor.rich.progress import (BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn,
                                               TimeElapsedColumn)
        from pip._vendor.rich.table import Table
        from pip._vendor.rich import box
        RICH = True
    except ImportError:
        RICH = False

GOLD, DIM, OK, WARN, BAD = "#E8C27A", "grey58", "green3", "yellow", "red3"
FANCY = RICH and (sys.stdout.isatty() or os.environ.get("STUDIO_FANCY") == "1") \
    and os.environ.get("STUDIO_PLAIN") != "1" and os.environ.get("NO_COLOR") is None
_REC = os.environ.get("STUDIO_RECORD")                 # dev aid: save the terminal output as an SVG
con = Console(highlight=False, soft_wrap=False, record=bool(_REC), force_terminal=bool(_REC) or None,
              width=118 if _REC else None, color_system="truecolor" if _REC else "auto") if FANCY else None
if _REC and con:
    import atexit
    atexit.register(lambda: con.save_svg(_REC, title="studio"))


def e(s):
    return escape(str(s)) if FANCY else str(s)


def say(markup, plain=None):
    if con:
        con.print(markup)
    else:
        print(plain if plain is not None else markup, flush=True)


def banner(title, subtitle=""):
    if con:
        con.print()
        con.print(f"[bold {GOLD}]◆ studio[/]  [bold]{e(title)}[/]" + (f"  [{DIM}]{e(subtitle)}[/]" if subtitle else ""))
        con.rule(style=DIM)
    else:
        print(f"── studio · {title}" + (f" · {subtitle}" if subtitle else ""), flush=True)


def info(msg):
    say(f"[{GOLD}]▸[/] {e(msg)}", f"▸ {msg}")


def step(label, msg):
    """A labelled line: '  voice   kokoro bf_emma'."""
    say(f"  [{DIM}]{label:<10}[/] {e(msg)}", f"  {label:<10} {msg}")


def ok(msg):
    say(f"[{OK}]✓[/] {e(msg)}", f"✓ {msg}")


def warn(msg):
    say(f"  [{WARN}]⚠[/] [{WARN}]{e(msg)}[/]", f"  ⚠ {msg}")


def error(msg):
    if con:
        con.print(Panel(e(msg), title="[bold]error", title_align="left", border_style=BAD, padding=(0, 1)))
    else:
        print(f"✖ {msg}", file=sys.stderr, flush=True)


def note(title, lines, style=GOLD):
    if not lines:
        return
    if con:
        con.print(Panel("\n".join(e(l) for l in lines), title=f"[bold]{e(title)}", title_align="left",
                        border_style=style, padding=(0, 1)))
    else:
        print(f"  {title}:", flush=True)
        for l in lines:
            print(f"   • {l}", flush=True)


def quality_bar(q, width=10):
    n = int(round(q * width))
    if con:
        col = OK if q >= 0.75 else (GOLD if q >= 0.5 else BAD)
        return f"[{col}]{'█' * n}[/][{DIM}]{'·' * (width - n)}[/]"
    return "█" * n + "·" * (width - n)


def table(columns, rows, title=None, caption=None):
    """columns: [(header, justify, style)] ; rows: lists of already-formatted strings (markup ok when FANCY)."""
    if con:
        t = Table(box=box.SIMPLE_HEAD, title=f"[bold]{e(title)}" if title else None, title_justify="left",
                  caption=caption, caption_justify="left", header_style=f"bold {GOLD}", pad_edge=False)
        for k, (h, j, st) in enumerate(columns):
            last = k == len(columns) - 1
            t.add_column(h, justify=j, style=st or None, no_wrap=True, overflow="ellipsis" if last else "fold",
                         ratio=1 if last else None)
        for r in rows:
            t.add_row(*r)
        con.print(t)
        return
    widths = [max(len(_plain(c[0])), *(len(_plain(r[i])) for r in rows)) if rows else len(c[0]) for i, c in enumerate(columns)]
    if title:
        print(title)
    print("  " + "  ".join(c[0].ljust(w) if c[1] == "left" else c[0].rjust(w) for c, w in zip(columns, widths)))
    for r in rows:
        print("  " + "  ".join((_plain(v).ljust(w) if c[1] == "left" else _plain(v).rjust(w)) for v, c, w in zip(r, columns, widths)))
    if caption:
        print(caption)


def _plain(s):
    import re
    return re.sub(r"\[/?[a-z0-9 #._]*\]", "", str(s))


@contextlib.contextmanager
def status(msg):
    """Spinner while something slow runs; yields update(message) to change its text."""
    if con:
        with con.status(f"[{DIM}]{e(msg)}[/]", spinner="dots", spinner_style=GOLD) as st:
            yield lambda m: st.update(f"[{DIM}]{e(m)}[/]")
    else:
        yield lambda m: None


@contextlib.contextmanager
def progress(label, total):
    """Progress bar; yields advance(description=None)."""
    if not con or total <= 1:
        yield lambda desc=None: None
        return
    with Progress(SpinnerColumn(style=GOLD), TextColumn("[progress.description]{task.description}"),
                  BarColumn(complete_style=GOLD, finished_style=OK), MofNCompleteColumn(), TimeElapsedColumn(),
                  console=con, transient=True) as p:
        task = p.add_task(label, total=total)

        def advance(desc=None):
            p.update(task, advance=1, description=e(desc) if desc else label)
        yield advance


# ── pictures in the terminal: colour thumbnails from half-block characters (Rich only; plain mode skips them)
try:
    from rich.text import Text
    from rich.table import Table as _Grid
except ImportError:                                    # pragma: no cover — the vendored copy
    try:
        from pip._vendor.rich.text import Text
        from pip._vendor.rich.table import Table as _Grid
    except ImportError:
        Text = _Grid = None

PICTURES = os.environ.get("STUDIO_PICTURES", "1") != "0"


def _pictures():
    return bool(con and Text and PICTURES and con.color_system in ("truecolor", "256"))


def frame_rgb(path, t=None, cols=10, rows=9):
    """A (rows*2) x cols RGB thumbnail of a video frame (at t seconds, default the middle) or a photo; None if unreadable."""
    try:
        import numpy as np
        w, h = cols, rows * 2
        ext = os.path.splitext(path)[1].lower()
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"):
            from PIL import Image, ImageOps
            im = ImageOps.fit(Image.open(path).convert("RGB"), (w, h), Image.LANCZOS)
            return np.asarray(im)
        import subprocess
        if t is None:
            from .util import probe
            p = probe(path) or {}
            t = (p.get("duration") or 0) / 2
        r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, t):.2f}", "-i", path, "-frames:v", "1",
                            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=area,crop={w}:{h}",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=20)
        if len(r.stdout) < w * h * 3:
            return None
        return np.frombuffer(r.stdout[:w * h * 3], np.uint8).reshape(h, w, 3)
    except Exception:                                  # noqa: BLE001 — a picture is a nicety, never a failure
        return None


def _blocks(rgb):
    """Rows of '▀' whose top half is one pixel and bottom half the next: square pixels on a 1:2 terminal cell."""
    lines = []
    for y in range(0, rgb.shape[0] - 1, 2):
        t = Text()
        for x in range(rgb.shape[1]):
            a, b = rgb[y, x], rgb[y + 1, x]
            t.append("▀", style=f"rgb({a[0]},{a[1]},{a[2]}) on rgb({b[0]},{b[1]},{b[2]})")
        lines.append(t)
    return lines


def filmstrip(items, title=None, cols=8, rows=7):
    """items: [(path, t or None, caption)] → a row of thumbnails with a caption under each (as many as fit)."""
    if not _pictures() or not items:
        return
    fit = max(1, (con.width - 2) // (cols + 2))
    shown, more = items[:fit], len(items) - fit
    grid = _Grid.grid(padding=(0, 1, 0, 0))
    cells = []
    for path, t, cap in shown:
        rgb = frame_rgb(path, t, cols, rows)
        if rgb is None:
            continue
        cell = Text("\n").join(_blocks(rgb))
        cell.append("\n" + str(cap)[:cols].ljust(cols), style=DIM)
        grid.add_column(width=cols, no_wrap=True)
        cells.append(cell)
    if not cells:
        return
    if more > 0:
        grid.add_column(no_wrap=True)
        cells.append(Text(f"\n\n\n+{more}", style=DIM))
    grid.add_row(*cells)
    if title:
        say(f"  [{DIM}]{e(title)}[/]", f"  {title}")
    con.print(grid)


def result_card(cover, title, facts, link=None, accent=GOLD):
    """A finished video: its cover beside the facts that matter ([(label, value markup)]); a plain line elsewhere."""
    if not _pictures() or not cover or not os.path.exists(cover):
        return False
    rgb = frame_rgb(cover, None, 12, 11)
    if rgb is None:
        return False
    info = Text.from_markup(f"[bold {accent}]{e(title)}[/]\n")
    for label, value in facts:
        info.append_text(Text.from_markup(f"[{DIM}]{label:<9}[/] {value}\n"))
    if link:
        info.append_text(Text.from_markup(f"[{DIM}]open     [/] [link=file://{link}][underline]{e(os.path.basename(link))}[/][/]"))
    grid = _Grid.grid(padding=(0, 2, 0, 0))
    grid.add_column(width=12, no_wrap=True); grid.add_column()
    grid.add_row(Text("\n").join(_blocks(rgb)), info)
    con.print(Panel(grid, border_style=accent, padding=(0, 1), expand=False))
    return True


def swatch(hex_colour):
    """'██' in a brand colour (markup), or '' in plain mode."""
    h = str(hex_colour or "").lstrip("#")
    if not con or len(h) != 6:
        return ""
    return f"[#{h}]██[/]"


def meter(x, width=10, good=0.75, ok_=0.5):
    """A small bar for a 0..1 score, coloured by how good it is."""
    return quality_bar(max(0.0, min(1.0, x)), width) if con else ""
