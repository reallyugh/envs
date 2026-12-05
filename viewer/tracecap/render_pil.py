"""Browser-free frame renderer.

Draws the same layout as ``static/viewer.html`` with Pillow, so a PNG stream and a video can be
made on machines where Chromium isn't installed (CI, locked-down sandboxes). Playwright output
is the reference; this is the fallback.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .adapter import Step, Trace

W, H = 1280, 800
PAD = 16

C = {
    "bg": (15, 17, 21),
    "panel": (23, 26, 33),
    "panel2": (29, 33, 42),
    "border": (42, 47, 58),
    "text": (230, 232, 236),
    "muted": (154, 163, 178),
    "accent": (122, 162, 247),
    "pass": (63, 185, 80),
    "fail": (248, 81, 73),
    "warn": (210, 153, 34),
    "teacher": (187, 154, 247),
    "rollout": (125, 207, 255),
    "term_bg": (11, 13, 16),
    "term_fg": (201, 209, 217),
    "add_bg": (24, 52, 32),
    "add_fg": (126, 231, 135),
    "del_bg": (64, 28, 30),
    "del_fg": (255, 161, 152),
    "hunk": (121, 192, 255),
}
LABEL_COLOR = {
    "instruction": "warn",
    "assistant": "accent",
    "tool_call": "teacher",
    "tool_result": "rollout",
    "verifier": "muted",
    "monitor": "pass",
}
LABELS = {"instruction": "TASK", "assistant": "ASSISTANT", "tool_call": "TOOL CALL", "tool_result": "OUTPUT", "monitor": "CLUSTER MONITOR", "verifier": "VERIFIER"}

_SANS = ["DejaVuSans.ttf", "Arial.ttf", "Helvetica.ttc", "LiberationSans-Regular.ttf"]
_SANS_B = ["DejaVuSans-Bold.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"]
_MONO = ["DejaVuSansMono.ttf", "Menlo.ttc", "LiberationMono-Regular.ttf", "Courier New.ttf"]
_DIRS = [
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "/System/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
    "/Library/Fonts",
    "C:/Windows/Fonts",
]


@lru_cache(maxsize=None)
def _font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    names = {"sans": _SANS, "bold": _SANS_B, "mono": _MONO}[kind]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
        for d in _DIRS:
            p = Path(d) / n
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size)
                except OSError:
                    pass
    return ImageFont.load_default(size=size)


def _wrap(text: str, font, width: int) -> list[str]:
    out: list[str] = []
    for raw in (text or "").replace("\t", "    ").split("\n"):
        if raw == "":
            out.append("")
            continue
        line = ""
        for ch in raw:
            if font.getlength(line + ch) > width and line:
                # break on the last space when there is one
                sp = line.rfind(" ")
                if sp > len(line) * 0.5:
                    out.append(line[:sp])
                    line = line[sp + 1 :] + ch
                else:
                    out.append(line)
                    line = ch
            else:
                line += ch
        out.append(line)
    return out


def clamp_lines(text: str, head: int, tail: int) -> list[str]:
    lines = (text or "").rstrip().split("\n")
    if len(lines) <= head + tail + 1:
        return lines
    return lines[:head] + [f"… {len(lines) - head - tail} lines omitted …"] + lines[-tail:]


class _Block:
    """A vertical stack of drawn lines for one step."""

    def __init__(self, width: int):
        self.width = width
        self.items: list[tuple[str, object]] = []  # (op, payload)
        self.h = 0

    def text(self, s: str, font, color, pad_x=0, bg=None, lh=None):
        lh = lh or int(font.size * 1.45)
        for ln in _wrap(s, font, self.width - 2 * pad_x - 4):
            self.items.append(("line", (ln, font, color, pad_x, bg, lh)))
            self.h += lh

    def gap(self, n: int):
        self.items.append(("gap", n))
        self.h += n

    def render(self, highlight: bool, label: str, label_color) -> Image.Image:
        inner_h = self.h + 34
        img = Image.new("RGB", (self.width + 24, inner_h + 12), C["bg"])
        d = ImageDraw.Draw(img)
        d.rounded_rectangle(
            (0, 0, self.width + 23, inner_h + 11),
            radius=8,
            fill=C["panel"],
            outline=C["accent"] if highlight else C["border"],
            width=2 if highlight else 1,
        )
        d.text((12, 10), label, font=_font("bold", 11), fill=label_color)
        y = 30
        for op, p in self.items:
            if op == "gap":
                y += p  # type: ignore[operator]
                continue
            ln, font, color, pad_x, bg, lh = p  # type: ignore[misc]
            if bg is not None:
                d.rectangle((12, y, 12 + self.width, y + lh), fill=bg)
            d.text((12 + pad_x + 2, y + 2), ln, font=font, fill=color)
            y += lh
        return img


def _step_block(i: int, s: Step, width: int, highlight: bool) -> Image.Image:
    b = _Block(width)
    sans, mono = _font("sans", 14), _font("mono", 13)
    head, tail = 24, 14
    if s.kind == "instruction":
        b.text("\n".join(clamp_lines(s.text, 30, 6)), sans, C["text"])
    elif s.kind == "assistant":
        if s.reasoning:
            b.text("reasoning: " + "\n".join(clamp_lines(s.reasoning, 10, 4)), _font("sans", 13), C["muted"])
            b.gap(6)
        if s.text:
            b.text("\n".join(clamp_lines(s.text, 30, 6)), sans, C["text"])
    elif s.kind == "tool_call":
        b.text("$ " + (s.command or s.tool), mono, C["term_fg"], pad_x=6, bg=C["term_bg"])
        if s.diff:
            b.gap(6)
            for ln in clamp_lines(s.diff, 40, 10):
                if ln.startswith(("+++", "---")):
                    col, bg = C["muted"], C["term_bg"]
                elif ln.startswith("@@") or ln.startswith("…"):
                    col, bg = C["hunk"], C["term_bg"]
                elif ln.startswith("+"):
                    col, bg = C["add_fg"], C["add_bg"]
                elif ln.startswith("-"):
                    col, bg = C["del_fg"], C["del_bg"]
                else:
                    col, bg = C["term_fg"], C["term_bg"]
                b.text(ln or " ", mono, col, pad_x=6, bg=bg)
        if s.blocked:
            b.gap(4)
            b.text("Blocked by guard: " + ", ".join(s.blocked), _font("bold", 13), C["fail"])
    elif s.kind == "tool_result":
        out = "\n".join(clamp_lines(s.text, head, tail)) if s.text.strip() else ""
        if out:
            b.text(out, mono, C["term_fg"], pad_x=6, bg=C["term_bg"])
        if s.stderr:
            b.text("\n".join(clamp_lines(s.stderr, 10, 6)), mono, C["del_fg"], pad_x=6, bg=C["term_bg"])
        if not out and not s.stderr:
            b.text("(no output)", mono, C["warn"], pad_x=6, bg=C["term_bg"])
        bits = []
        if s.exit_code is not None:
            bits.append(f"exit {s.exit_code}")
        if s.duration_s:
            bits.append(f"{s.duration_s:.1f}s")
        if s.truncated:
            bits.append("output truncated by harness")
        if bits:
            b.gap(4)
            b.text(" · ".join(bits), _font("mono", 12), C["fail"] if s.exit_code not in (None, 0) else C["pass"])
        if s.blocked:
            b.text("Blocked by guard: " + ", ".join(s.blocked), _font("bold", 13), C["fail"])
    elif s.kind == "monitor":
        b.text("\n".join(clamp_lines(s.text, 20, 6)), mono, C["term_fg"], pad_x=6, bg=C["term_bg"])
    elif s.kind == "verifier":
        verdict = {True: ("PASS", C["pass"]), False: ("FAIL", C["fail"])}.get(s.passed, ("UNSCORED", C["muted"]))
        r = f"   reward {s.reward:.3f}" if s.reward is not None else ""
        b.text(verdict[0] + r, _font("bold", 20), verdict[1])
        if s.text:
            b.gap(4)
            b.text("\n".join(clamp_lines(s.text, 16, 8)), mono, C["term_fg"], pad_x=6, bg=C["term_bg"])
    else:
        b.text("\n".join(clamp_lines(s.text, 20, 6)) or s.kind, sans, C["text"])
    label = f"#{i + 1}  {LABELS.get(s.kind, s.kind.upper())}" + (f"  [{s.tool}]" if s.tool else "")
    return b.render(highlight, label, C[LABEL_COLOR.get(s.kind, "muted")])


def _header(trace: Trace, cur: int, n: int) -> Image.Image:
    m = trace.meta
    img = Image.new("RGB", (W, 78), C["panel"])
    d = ImageDraw.Draw(img)
    x = PAD
    title = str(m.get("task") or trace.id)
    d.text((x, 10), title, font=_font("bold", 16), fill=C["text"])
    x += int(_font("bold", 16).getlength(title)) + 14
    badges = []
    if m.get("source"):
        badges.append((str(m["source"]), C.get(str(m["source"]), C["muted"])))
    if m.get("category"):
        badges.append((str(m["category"]), C["muted"]))
    if m.get("passed") is not None:
        rw = f" · {float(m['reward']):.2f}" if m.get("reward") is not None else ""
        badges.append(("pass" + rw if m["passed"] else "fail" + rw, C["pass"] if m["passed"] else C["fail"]))
    if m.get("example"):
        badges.append(("hand-written example", C["warn"]))
    f = _font("sans", 12)
    for txt, col in badges:
        w = int(f.getlength(txt)) + 16
        d.rounded_rectangle((x, 9, x + w, 31), radius=11, outline=col, width=1)
        d.text((x + 8, 13), txt, font=f, fill=col)
        x += w + 8
    counter = f"step {cur + 1}/{n}"
    d.text((W - PAD - _font("mono", 12).getlength(counter), 13), counter, font=_font("mono", 12), fill=C["muted"])
    bits = [f"{k}: {m[k]}" for k in ("model", "env", "stop_reason", "tool_calls") if m.get(k) not in (None, "")]
    bits.append(f"id: {trace.id}")
    meta = "  ·  ".join(bits)
    while f.getlength(meta) > W - 2 * PAD and len(meta) > 10:
        meta = meta[:-4] + "…"
    d.text((PAD, 42), meta, font=f, fill=C["muted"])
    d.rectangle((PAD, 66, W - PAD, 69), fill=C["panel2"])
    d.rectangle((PAD, 66, PAD + int((W - 2 * PAD) * (cur + 1) / max(n, 1)), 69), fill=C["accent"])
    d.line((0, 77, W, 77), fill=C["border"])
    return img


def _dim(img: Image.Image) -> Image.Image:
    return Image.blend(img, Image.new("RGB", img.size, C["bg"]), 0.45)


def render_frame(trace: Trace, cur: int) -> Image.Image:
    n = len(trace.steps)
    frame = Image.new("RGB", (W, H), C["bg"])
    hdr = _header(trace, cur, n)
    frame.paste(hdr, (0, 0))
    content_w = min(1100, W - 2 * PAD) - 24
    x0 = (W - (content_w + 24)) // 2
    area_top, area_bot = hdr.height + 10, H - 12
    avail = area_bot - area_top

    current = _step_block(cur, trace.steps[cur], content_w, True)
    if current.height >= avail:
        # the current step alone overflows: show its top
        frame.paste(current.crop((0, 0, current.width, avail)), (x0, area_top))
    else:
        blocks = [current]
        used = current.height
        j = cur - 1
        while j >= 0 and used < avail:
            b = _dim(_step_block(j, trace.steps[j], content_w, False))
            blocks.insert(0, b)
            used += b.height + 8
            j -= 1
        if used <= avail:
            # everything so far fits: flow from the top, like the HTML viewer
            y = area_top
            for b in blocks:
                frame.paste(b, (x0, y))
                y += b.height + 8
        else:
            # bottom-anchor the current step; the oldest visible step is cut at the top
            y = area_bot
            for b in reversed(blocks):
                y -= b.height
                top_crop = max(0, area_top - y)
                piece = b.crop((0, top_crop, b.width, b.height)) if top_crop else b
                frame.paste(piece, (x0, max(y, area_top)))
                y -= 8
                if y <= area_top:
                    break
    # header drawn last so a cropped block never covers it
    frame.paste(hdr, (0, 0))
    return frame


def render_trace(trace: Trace, frames_dir: Path) -> list[Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(len(trace.steps)):
        p = frames_dir / f"{i + 1:04d}.png"
        render_frame(trace, i).save(p, optimize=True)
        paths.append(p)
    return paths
