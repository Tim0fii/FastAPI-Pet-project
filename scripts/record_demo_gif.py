"""Record docs/demo.gif: runs scripts/demo.sh against the running stack and renders the
terminal output, followed by the saga events taken from the services' JSON logs.

    make up
    uv run --with pillow python scripts/record_demo_gif.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "demo.gif"
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
]
WIDTH, HEIGHT, PAD, SIZE = 1200, 720, 18, 15
BG, FG = (24, 26, 33), (220, 223, 228)
COLORS = {"36": (97, 214, 214), "32": (120, 220, 120), "33": (229, 192, 123), "35": (198, 120, 221)}
ANSI = re.compile(r"\x1b\[([0-9;]*)m")
SAGA_EVENTS = {
    "order_created": "33",
    "event_published": "35",
    "stock_reserved": "32",
    "stock_rejected": "33",
    "order_status_changed": "32",
    "email_sent": "36",
}


def font() -> ImageFont.FreeTypeFont:
    for path in FONT_PATHS:
        if Path(path).exists():
            return ImageFont.truetype(path, SIZE)
    sys.exit("no monospace font found")


def parse(line: str) -> list[tuple[str, tuple[int, int, int]]]:
    """Split a line with ANSI colour codes into (text, rgb) segments."""
    segments, color, pos = [], FG, 0
    for m in ANSI.finditer(line):
        if m.start() > pos:
            segments.append((line[pos : m.start()], color))
        codes = m.group(1).split(";")
        color = next((COLORS[c] for c in codes if c in COLORS), FG)
        pos = m.end()
    segments.append((line[pos:], color))
    return segments


def render(lines: list[str], f: ImageFont.FreeTypeFont) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        draw.ellipse((PAD + i * 22, 10, PAD + i * 22 + 12, 22), fill=color)
    draw.text(
        (WIDTH // 2 - 150, 8), "make demo  —  order saga end-to-end", font=f, fill=(150, 150, 160)
    )
    line_h = SIZE + 5
    visible = (HEIGHT - 40 - PAD) // line_h
    y = 36
    for line in lines[-visible:]:
        x = PAD
        for text, color in parse(line):
            draw.text((x, y), text, font=f, fill=color)
            x += int(f.getlength(text))
        y += line_h
    return img


def saga_log_lines(since: str) -> list[str]:
    out = subprocess.run(
        [
            "docker",
            "compose",
            "logs",
            "--no-color",
            "--no-log-prefix",
            "--since",
            since,
            "catalog",
            "orders",
            "notifications",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    events = []
    for raw in out.splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if rec.get("event") in SAGA_EVENTS:
            detail = rec.get("event_type") or rec.get("status") or rec.get("subject") or ""
            events.append((rec["timestamp"], rec["service"], rec["event"], detail))
    events.sort()
    return [
        f"  {ts[11:23]}  {svc:<13} \x1b[{SAGA_EVENTS[ev]}m{ev:<21}\x1b[0m {detail}"
        for ts, svc, ev, detail in events
    ]


def main() -> None:
    f = font()
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1))
    lines = ["$ make demo"]
    frames: list[tuple[Image.Image, int]] = [(render(lines, f), 900)]
    proc = subprocess.Popen(
        ["bash", "scripts/demo.sh"], cwd=ROOT, stdout=subprocess.PIPE, text=True
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        lines.append(line.rstrip("\n"))
        frames.append((render(lines, f), 700 if "▶" in line else 350))
    if proc.wait() != 0:
        sys.exit("demo failed")
    time.sleep(1)
    lines += ["", "\x1b[1;36m▶ What happened behind the scenes (service JSON logs)\x1b[0m"]
    frames.append((render(lines, f), 900))
    for log_line in saga_log_lines(since):
        lines.append(log_line)
        frames.append((render(lines, f), 220))
    frames.append((render(lines, f), 5000))

    images = [img for img, _ in frames]
    images[0].save(
        OUT,
        save_all=True,
        append_images=images[1:],
        duration=[d for _, d in frames],
        loop=0,
        optimize=True,
    )
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} KiB, {len(images)} frames)")


if __name__ == "__main__":
    main()
