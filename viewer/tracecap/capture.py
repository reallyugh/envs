"""Write per-trace viewer pages, then capture a PNG per step and encode videos.

Output layout (one folder per trace)::

    <out>/<trace id>/index.html     self-contained step viewer (open in any browser)
    <out>/<trace id>/trace.json     normalized, redacted trace
    <out>/<trace id>/frames/0001.png ...  one PNG per step
    <out>/<trace id>/contact.png    every step on one sheet, for a quick scan
    <out>/<trace id>/video.webm     the frames as a video (or Playwright's own recording)
    <out>/<trace id>/video.mp4      H.264 copy, when ffmpeg is available

Renderers: ``playwright`` drives headless Chromium over ``index.html`` (the reference look);
``pil`` draws the same layout with Pillow and needs no browser. ``auto`` uses Playwright when
Chromium launches and falls back to Pillow otherwise.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .adapter import Step, Trace

STATIC = Path(__file__).resolve().parent.parent / "static"
VIEWPORT = {"width": 1280, "height": 800}


def dwell_seconds(s: Step) -> float:
    """How long a step stays on screen in the video (mirrors dwellMs in viewer.html)."""
    if s.kind == "verifier":
        return 2.5
    n = len(s.text) + len(s.diff) + len(s.command) + len(s.reasoning)
    return min(4.0, 0.9 + n * 0.006)


def _embed_json(obj) -> str:
    # Safe inside <script type="application/json">: no early </script>, no HTML comments.
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def write_viewer(trace: Trace, trace_dir: Path) -> Path:
    trace_dir.mkdir(parents=True, exist_ok=True)
    data = trace.to_dict()
    (trace_dir / "trace.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tpl = (STATIC / "viewer.html").read_text(encoding="utf-8")
    html = tpl.replace("__TRACE_JSON__", _embed_json(data))
    out = trace_dir / "index.html"
    out.write_text(html, encoding="utf-8")
    return out


# --------------------------------------------------------------------------- renderers


def playwright_available() -> tuple[bool, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, "python package 'playwright' is not installed (pip install playwright)"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            b.close()
        return True, ""
    except Exception as e:  # noqa: BLE001 - report any launch failure
        msg = str(e)
        if "Executable doesn't exist" in msg or "playwright install" in msg:
            return False, "Chromium is not installed for Playwright (python -m playwright install chromium)"
        first = msg.strip().splitlines()[0][:160] if msg.strip() else type(e).__name__
        return False, f"Chromium did not launch: {first}"


def _capture_playwright(traces: Sequence[Trace], out: Path, record_video: bool) -> dict[str, str]:
    from playwright.sync_api import sync_playwright

    notes: dict[str, str] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for t in traces:
            tdir = out / t.id
            frames = tdir / "frames"
            frames.mkdir(parents=True, exist_ok=True)
            vid_tmp = Path(tempfile.mkdtemp(prefix="tracecap_vid_"))
            ctx_kwargs = {"viewport": VIEWPORT, "device_scale_factor": 1}
            if record_video:
                ctx_kwargs.update(record_video_dir=str(vid_tmp), record_video_size=VIEWPORT)
            ctx = browser.new_context(**ctx_kwargs)
            page = ctx.new_page()
            page.goto((tdir / "index.html").resolve().as_uri() + "?capture=1")
            page.wait_for_function("window.tracecap && window.tracecap.count >= 0")
            n = page.evaluate("window.tracecap.count")
            for i in range(n):
                page.evaluate(f"window.tracecap.goto({i})")
                page.wait_for_timeout(80)
                page.screenshot(path=str(frames / f"{i + 1:04d}.png"))
                if record_video:
                    page.wait_for_timeout(int(dwell_seconds(t.steps[i]) * 1000) - 80)
            video = page.video
            ctx.close()  # finalizes the recording
            if record_video and video is not None:
                src = Path(video.path())
                if src.exists():
                    shutil.move(str(src), tdir / "video.webm")
                    notes[t.id] = "recorded"
            shutil.rmtree(vid_tmp, ignore_errors=True)
        browser.close()
    return notes


def _capture_pil(traces: Sequence[Trace], out: Path) -> dict[str, str]:
    from .render_pil import render_trace

    for t in traces:
        render_trace(t, out / t.id / "frames")
    return {}


# --------------------------------------------------------------------------- encoding


def ffmpeg_bin() -> str | None:
    return shutil.which("ffmpeg")


def encode_frames(trace: Trace, tdir: Path, fps: int = 5, make_webm: bool = True) -> list[str]:
    """Turn frames/*.png into video.webm + video.mp4, holding each step for its dwell time."""
    ff = ffmpeg_bin()
    if not ff:
        return []
    frames = sorted((tdir / "frames").glob("*.png"))
    if not frames:
        return []
    lst = tdir / "frames" / "concat.txt"
    lines = []
    for f, s in zip(frames, trace.steps):
        lines += [f"file '{f.name}'", f"duration {dwell_seconds(s):.2f}"]
    lines.append(f"file '{frames[-1].name}'")  # concat demuxer needs the last frame repeated
    lst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    made = []
    base = [ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-fps_mode", "cfr", "-r", str(fps)]
    vf = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"]
    try:
        if make_webm:
            subprocess.run(base + vf + ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "36", "-row-mt", "1", "-deadline", "realtime", "-cpu-used", "8", str(tdir / "video.webm")], check=True)
            made.append("video.webm")
        subprocess.run(base + vf + ["-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-movflags", "+faststart", str(tdir / "video.mp4")], check=True)
        made.append("video.mp4")
    except subprocess.CalledProcessError:
        pass
    finally:
        lst.unlink(missing_ok=True)
    return made


def webm_to_mp4(tdir: Path) -> bool:
    ff = ffmpeg_bin()
    src = tdir / "video.webm"
    if not ff or not src.exists():
        return False
    r = subprocess.run(
        [ff, "-y", "-loglevel", "error", "-i", str(src), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
         "-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-movflags", "+faststart", str(tdir / "video.mp4")],
        check=False,
    )
    return r.returncode == 0


def contact_sheet(tdir: Path, cols: int = 4, thumb_w: int = 400) -> Path | None:
    from PIL import Image, ImageDraw

    frames = sorted((tdir / "frames").glob("*.png"))
    if not frames:
        return None
    first = Image.open(frames[0])
    tw, th = thumb_w, int(first.height * thumb_w / first.width)
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 8) + 8, rows * (th + 8) + 8), (15, 17, 21))
    d = ImageDraw.Draw(sheet)
    for i, f in enumerate(frames):
        im = Image.open(f).convert("RGB").resize((tw, th))
        x, y = 8 + (i % cols) * (tw + 8), 8 + (i // cols) * (th + 8)
        sheet.paste(im, (x, y))
        d.rectangle((x, y + th - 18, x + 34, y + th), fill=(122, 162, 247))
        d.text((x + 4, y + th - 15), f"{i + 1}", fill=(15, 17, 21))
    p = tdir / "contact.png"
    sheet.save(p, optimize=True)
    # small thumbnail of the final step for the gallery
    Image.open(frames[-1]).convert("RGB").resize((480, int(480 * first.height / first.width))).save(tdir / "thumb.png", optimize=True)
    return p


# --------------------------------------------------------------------------- driver


@dataclass
class CaptureResult:
    trace_id: str
    frames: int
    files: list[str]
    renderer: str
    note: str = ""


def _worker(args: tuple[list[dict], str, str, str, bool]) -> list[CaptureResult]:
    trace_dicts, out_s, renderer, video_mode, webm = args
    out = Path(out_s)
    traces = [Trace.from_dict(d) for d in trace_dicts]
    record = video_mode == "recorded" and renderer == "playwright"
    notes = _capture_playwright(traces, out, record) if renderer == "playwright" else _capture_pil(traces, out)
    results = []
    for t in traces:
        tdir = out / t.id
        files = []
        if notes.get(t.id) == "recorded":
            files.append("video.webm")
            if webm_to_mp4(tdir):
                files.append("video.mp4")
        else:
            files += encode_frames(t, tdir, make_webm=webm)
        if contact_sheet(tdir):
            files += ["contact.png", "thumb.png"]
        n = len(list((tdir / "frames").glob("*.png")))
        results.append(CaptureResult(t.id, n, files, renderer, "" if ffmpeg_bin() else "ffmpeg not found: no video"))
    return results


def capture_all(
    traces: Sequence[Trace],
    out: Path,
    renderer: str = "auto",
    video_mode: str = "frames",
    workers: int = 1,
    webm: bool = True,
) -> tuple[str, str, list[CaptureResult]]:
    """Render every trace, split across ``workers`` processes (each with its own browser).
    Returns (renderer used, why Playwright was skipped if it was, per-trace results)."""
    reason = ""
    if renderer in ("auto", "playwright"):
        ok, why = playwright_available()
        if ok:
            renderer = "playwright"
        elif renderer == "playwright":
            raise SystemExit(f"Playwright renderer unavailable: {why}")
        else:
            renderer, reason = "pil", why
    for t in traces:
        write_viewer(t, out / t.id)

    payload = [t.to_dict() for t in traces]
    workers = max(1, min(workers, len(payload) or 1))
    chunks = [payload[i::workers] for i in range(workers)]
    results: list[CaptureResult] = []
    if workers == 1:
        results = _worker((chunks[0], str(out), renderer, video_mode, webm))
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for r in ex.map(_worker, [(c, str(out), renderer, video_mode, webm) for c in chunks]):
                results.extend(r)
    order = {t.id: i for i, t in enumerate(traces)}
    results.sort(key=lambda r: order.get(r.trace_id, 0))
    return renderer, reason, results
