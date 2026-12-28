"""Rebuild demo.gif with Python 3.11+ and Pillow. No live API traffic."""

import argparse
import re
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentop.demo import frame
from agentop.tui import ALERT, BG, RED, render

COLS, ROWS = 118, 31
CW, CH = 10, 20
PAD_X, PAD_Y, TITLE = 22, 16, 42
WIDTH, HEIGHT = COLS * CW + PAD_X * 2, ROWS * CH + PAD_Y * 2 + TITLE
FPS, SECONDS = 5, 10
TRIP_AT = 5.0
SIM_SECONDS = 20
FRAME_MS = 1000 // FPS
SGR = re.compile(r"\x1b\[([\d;]*)m")
TEXT, BASE = (225, 233, 241), tuple(bytes.fromhex(BG))
ALERT_RGB = tuple(bytes.fromhex(ALERT))
RED_RGB = tuple(bytes.fromhex(RED))
CRIMSON_RGB = (201, 59, 71)  # #c93b47 pulsed alert border
BORDER_GLYPHS = frozenset("╭─╮│╰╯┏━┓┃┗┛╔═╗║╚╝")
BRAILLE_DOTS = (
    (0x01, 0, 0), (0x02, 0, 1), (0x04, 0, 2), (0x40, 0, 3),
    (0x08, 1, 0), (0x10, 1, 1), (0x20, 1, 2), (0x80, 1, 3),
)


def load_font(path):
    for candidate in ([path] if path else ["CascadiaMono.ttf", "DejaVuSansMono.ttf", "Menlo.ttc"]):
        try:
            return ImageFont.truetype(candidate, 17)
        except OSError:
            pass
    raise SystemExit("Supply a monospace font with box drawing characters using --font PATH.")


def load_bold_font(path):
    candidates = []
    if path:
        p = Path(path)
        candidates.extend([
            str(p.with_name(f"{p.stem}-Bold{p.suffix}")),
            str(p.with_name(f"{p.stem}Bold{p.suffix}")),
        ])
    else:
        candidates.extend(["CascadiaMono-Bold.ttf", "DejaVuSansMono-Bold.ttf"])
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, 17)
        except OSError:
            pass
    return None


def _lerp(a, b, frac):
    return a + (b - a) * frac


def _blend_dim(fg, bg):
    """Blend foreground 55% toward background for SGR dim (\x1b[2m)."""
    return tuple(round(f * 0.45 + b * 0.55) for f, b in zip(fg, bg))


def _interp_history(h0, h1, frac):
    """Peak-preserving sub-second scroll so bars glide without vertical peak wobble."""
    out = []
    last = len(h0) - 1
    for i, (a, b) in enumerate(zip(h0, h1)):
        if i == last and b >= a:
            w = frac
        elif b > a:
            w = min(1.0, 2.0 * frac)
        elif b < a:
            w = max(0.0, 2.0 * frac - 1.0)
        else:
            w = frac
        out.append(a + (b - a) * w)
    return out


def _demo_time(t):
    """Map 10.0s GIF timeline onto demo.frame(0..20) with a crisp breaker trip at t=5.0s."""
    if t < 2.0:
        # 0.0s-2.0s (frames 0-9): 4 parallel 2026 agents cruising cleanly.
        return t
    if t < TRIP_AT:
        # 2.0s-4.8s (frames 10-24): TS2322 compile-error loop (1/5 -> 4/5), spend surges into amber/red ($0.70 -> $1.95).
        return min(14.95, 2.0 + (t - 2.0) * (12.5 / 2.8))
    # 5.0s-9.8s (frames 25-49): tripped at $2.00 / $2.00, other 3 agents stay active, sparkline drops.
    return min(float(SIM_SECONDS), 15.0 + (t - TRIP_AT))


def _blocked_count(t):
    if t < 5.8:
        return 0
    if t < 7.2:
        return 1
    if t < 8.6:
        return 2
    return 3


def interpolated_frame(snapshots, t):
    """Interpolate smooth sub-second telemetry while keeping breaker trip sharp at t=5.0s."""
    sim_t = _demo_time(t)
    sec = min(int(sim_t), len(snapshots) - 2)
    frac = sim_t - sec
    s0, s1 = snapshots[sec], snapshots[sec + 1]
    next_by_id = {s["id"]: s for s in s1["sessions"]}
    tripped = t >= TRIP_AT
    blocked_target = _blocked_count(t) if tripped else 0

    sessions = []
    for a in s0["sessions"]:
        b = next_by_id.get(a["id"], a)
        row = dict(a)
        for key in ("cost", "spent", "rpm"):
            row[key] = _lerp(a[key], b[key], frac)
        for key in ("tpm", "input", "cached", "output"):
            row[key] = round(_lerp(a[key], b[key], frac))
        if tripped and row["id"] == "api-build":
            row["blocked"] = blocked_target
        sessions.append(row)

    events = [e.copy() for e in s0["events"]]
    if tripped and blocked_target:
        existing = sum(1 for e in events if e["kind"] == "block" and e["sid"] == "api-build")
        for count in range(existing + 1, blocked_target + 1):
            events.insert(0, dict(
                time=s0["now"],
                sid="api-build",
                kind="block",
                message=f"Request blocked ({count} total)",
            ))

    state = dict(s0)
    state["sessions"] = sessions
    state["events"] = events
    state["history"] = _interp_history(s0["history"], s1["history"], frac)
    return state


def _parse_sgr(span, fg, bg, bold, dim):
    """Parse ANSI SGR parameters including combined bold/dim/truecolour sequences."""
    codes = [int(n) if n else 0 for n in span.split(";")] if span else [0]
    i = 0
    while i < len(codes):
        code = codes[i]
        if code == 0:
            fg, bg, bold, dim = TEXT, BASE, False, False
            i += 1
        elif code == 1:
            bold = True
            i += 1
        elif code == 2:
            dim = True
            i += 1
        elif code == 22:
            bold = False
            dim = False
            i += 1
        elif code == 38 and i + 4 < len(codes) and codes[i + 1] == 2:
            fg = (codes[i + 2], codes[i + 3], codes[i + 4])
            i += 5
        elif code == 48 and i + 4 < len(codes) and codes[i + 1] == 2:
            bg = (codes[i + 2], codes[i + 3], codes[i + 4])
            i += 5
        elif code == 39:
            fg = TEXT
            i += 1
        elif code == 49:
            bg = BASE
            i += 1
        else:
            raise ValueError(f"Unknown TUI style: {codes}")
    return fg, bg, bold, dim


def make_glyph_cache(font, bold_font=None):
    @lru_cache(maxsize=8192)
    def glyph(char, fg, bg, bold=False):
        # Clipping the glyph to one cell keeps adjacent background colors intact.
        tile = Image.new("RGB", (CW, CH), bg)
        if "▁" <= char <= "█":
            height = round(CH * (ord(char) - ord("▁") + 1) / 8)
            tile.paste(fg, (0, CH - height, CW, CH))
        elif "▉" <= char <= "▏":
            width = round(CW * (ord("▏") - ord(char) + 1) / 8)
            tile.paste(fg, (0, 0, width, CH))
        elif "\u2800" <= char <= "\u28ff":
            # Render Unicode Braille patterns directly as a crisp 2x4 dot grid.
            bits = ord(char) - 0x2800
            if bits:
                step_x, step_y = CW // 2, CH // 4
                for mask, cx, cy in BRAILLE_DOTS:
                    if bits & mask:
                        x0 = cx * step_x + 1
                        y0 = cy * step_y + 1
                        tile.paste(fg, (x0, y0, x0 + 3, y0 + 3))
        else:
            draw = ImageDraw.Draw(tile)
            if bold and bold_font is not None:
                draw.text((CW / 2, CH / 2), char, fg, bold_font, anchor="mm")
            elif bold:
                draw.text((CW / 2, CH / 2), char, fg, font, anchor="mm")
                draw.text((CW / 2 + 1, CH / 2), char, fg, font, anchor="mm")
            else:
                draw.text((CW / 2, CH / 2), char, fg, font, anchor="mm")
        return tile

    return glyph


def terminal(ansi, font, elapsed, *, pulse_border=False, glyph_fn=None):
    """Draw the TUI's RGB foreground/background/bold/dim SGR subset in fixed cells."""
    screen = Image.new("RGB", (WIDTH, HEIGHT), BASE)
    draw = ImageDraw.Draw(screen)
    draw.rectangle((0, 0, WIDTH, TITLE - 1), "#1c212b")
    draw.line((0, TITLE - 1, WIDTH, TITLE - 1), "#313947")
    lights = Image.new("RGB", (56 * 4, 16 * 4), "#1c212b")
    for i, color in enumerate(("#ff736e", "#ffbe5b", "#5cd599")):
        x = 8 + 80 * i
        ImageDraw.Draw(lights).ellipse((x, 8, x + 47, 55), color)
    screen.paste(lights.resize((56, 16), Image.Resampling.LANCZOS), (PAD_X - 2, 13))
    draw.text((WIDTH // 2, TITLE // 2), "agentop --demo", "#c5cfdf", font, anchor="mm")
    draw.text((WIDTH - PAD_X, TITLE // 2), f"00:{int(elapsed):02d} / 00:{SECONDS:02d}", "#96a6bd", font, anchor="rm")

    glyph = glyph_fn or make_glyph_cache(font)

    lines = ansi.splitlines()
    if len(lines) != ROWS:
        raise ValueError(f"TUI returned {len(lines)} rows, expected {ROWS}")
    fg, bg, bold, dim = TEXT, BASE, False, False
    for row, line in enumerate(lines):
        col = 0
        spans = SGR.split(line)
        for i, span in enumerate(spans):
            if i % 2:
                fg, bg, bold, dim = _parse_sgr(span, fg, bg, bold, dim)
                continue
            for char in span:
                cell_fg = (CRIMSON_RGB if pulse_border and bg == ALERT_RGB
                           and fg == RED_RGB and char in BORDER_GLYPHS else fg)
                if dim:
                    cell_fg = _blend_dim(cell_fg, bg)
                screen.paste(glyph(char, cell_fg, bg, bold), (PAD_X + col * CW, TITLE + PAD_Y + row * CH))
                col += 1
        if col != COLS:
            raise ValueError(f"Row {row} has {col} cells, expected {COLS}")
    return screen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", help="Path to Cascadia Mono or similar monospace font")
    parser.add_argument("--out", type=Path, default=ROOT / "demo.gif")
    args = parser.parse_args()
    font = load_font(args.font)
    bold_font = load_bold_font(args.font)
    glyph_fn = make_glyph_cache(font, bold_font)
    snapshots = [frame(second) for second in range(SIM_SECONDS + 1)]
    images = []
    total_frames = SECONDS * FPS
    trip_frame = int(TRIP_AT * FPS)
    for index in range(total_frames):
        t = index / FPS
        state = interpolated_frame(snapshots, t)
        ansi = render(state, COLS, ROWS, url="http://127.0.0.1:8787")
        if ("Circuit Breaker Triggered" in SGR.sub("", ansi)) != (t >= TRIP_AT):
            raise ValueError(f"Unexpected breaker state at t={t:.2f}")
        pulse_border = (index >= trip_frame) and (((index - trip_frame) // 2) % 2 == 1)
        images.append(terminal(ansi, font, t, pulse_border=pulse_border, glyph_fn=glyph_fn))

    # Share one palette across normal, amber, red, tripped, and pulsed states to
    # avoid flicker and let the GIF encoder store only regions that changed.
    keyframes = (0, 20, 24, trip_frame, trip_frame + 2)
    samples = Image.new("RGB", (WIDTH, HEIGHT * len(keyframes)))
    for i, index in enumerate(keyframes):
        samples.paste(images[index], (0, i * HEIGHT))
    palette = samples.quantize(colors=256)
    frames = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in images]
    frames[0].save(args.out, save_all=True, append_images=frames[1:], loop=0,
                   duration=FRAME_MS, disposal=1, optimize=True)
    with Image.open(args.out) as gif:
        duration = 0
        for index in range(gif.n_frames):
            gif.seek(index)
            gif.load()
            duration += gif.info["duration"]
        if duration != SECONDS * 1000:
            raise ValueError(f"Unexpected GIF duration of {duration} ms")
        size_kb = args.out.stat().st_size / 1024
        print(f"{args.out}  {gif.size}  {gif.n_frames} frames  {duration / 1000:g}s  {size_kb:.1f} KB")


if __name__ == "__main__":
    main()
