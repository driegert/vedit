"""Detecting the picture rectangle inside a video: letterboxing and side panels.

Teams (and similar) recordings put the shared screen inside a black-bordered rectangle,
sometimes with a small non-black item inside an otherwise-black border (a participant
tile, a name label). `detect` samples a handful of frames, has ffmpeg threshold each one
to black/non-black and reduce it to a per-column and per-row non-black fraction, averages
those fractions across the samples, and finds the picture as the longest run of "mostly
non-black" columns crossed with the longest run of "mostly non-black" rows.

Pure Python + ffmpeg subprocess calls -- no numpy. Any ffmpeg trouble here must not make
`vedit probe` fail, so `detect` never raises.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

from . import media
from .geometry import Rect
from .media import MediaInfo

THRESHOLD = 20        # pixel value (0-255) above which a pixel counts as non-black
LEVEL = 0.3            # non-black fraction a column/row needs to count as "content"
ITEM_LEVEL = 0.005     # mean fraction inside a border strip above which something is there
MIN_FRACTION = 0.5     # a content run shorter than this, on either axis, isn't a border pattern
MAX_FRACTION = 0.97    # a run this long on both axes means there's no border worth reporting


@dataclass(frozen=True)
class Layout:
    content: Rect             # the picture, even-snapped
    borders: dict[str, int]   # left/top/right/bottom px outside the content -- all four keys
    items: dict[str, bool]    # for each side with a border > 0: something non-black sits there


def _sample(ffmpeg_bin: str, path, t: float, width: int, height: int,
            threshold: int) -> tuple[list[float], list[float]] | None:
    """(column fractions, row fractions) for one frame, or None on any ffmpeg trouble.

    ffmpeg thresholds the frame to 0/255; the per-column and per-row means are summed
    here, in Python, over the raw bytes. That is exact and costs ~3 ms per 1080p frame.
    The tempting shortcut -- `scale=iw:1:flags=area` / `scale=1:ih:flags=area` to have
    swscale do the averaging -- is silently wrong: its "area" filter has a capped tap
    count, so collapsing an axis straight to one pixel subsamples instead of averaging
    (a 20-row white bar in a 360-row frame came back as 0.0, not 0.056; a 60-column bar
    in 1920 as 0.0, not 0.031). An intermediate size helps but is still off by a third.
    """
    lut = f"format=gray,lutyuv=y='if(gt(val,{threshold}),255,0)'"
    proc = subprocess.run(
        [ffmpeg_bin, "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
         "-frames:v", "1", "-vf", lut, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
    )
    if proc.returncode != 0 or len(proc.stdout) != width * height:
        return None
    raw = memoryview(proc.stdout)
    cols = [sum(raw[x::width]) / (255.0 * height) for x in range(width)]
    rows = [sum(raw[y * width:(y + 1) * width]) / (255.0 * width) for y in range(height)]
    return cols, rows


def profiles(info: MediaInfo, times: list[float],
             *, threshold: int = THRESHOLD) -> tuple[list[float], list[float]]:
    """Mean non-black fraction per column (C[x]) and per row (R[y]), averaged over `times`.

    A sample that fails to probe (a transient decode hiccup) is skipped rather than
    treated as an error; the average is over however many samples actually returned.
    Returns ([], []) when every sample failed.
    """
    ffmpeg_bin = media.ffmpeg()
    width, height = info.width, info.height
    col_totals = [0.0] * width
    row_totals = [0.0] * height
    n = 0
    for t in times:
        sample = _sample(ffmpeg_bin, info.path, t, width, height, threshold)
        if sample is None:
            continue
        cols, rows = sample
        for i, v in enumerate(cols):
            col_totals[i] += v
        for i, v in enumerate(rows):
            row_totals[i] += v
        n += 1
    if n == 0:
        return [], []
    return [c / n for c in col_totals], [r / n for r in row_totals]


def _longest_run(values: list[float], level: float) -> tuple[int, int]:
    """(start, length) of the longest contiguous run with value >= level."""
    best_start = best_len = 0
    start = None
    for i, v in enumerate(values):
        if v >= level:
            if start is None:
                start = i
        elif start is not None:
            if i - start > best_len:
                best_start, best_len = start, i - start
            start = None
    if start is not None and len(values) - start > best_len:
        best_start, best_len = start, len(values) - start
    return best_start, best_len


def _snap_even(lo: int, hi: int, limit: int) -> tuple[int, int]:
    """Snap `lo` down and `hi` up to even, within [0, limit].

    An odd `limit` (an odd-sized source) pulls `hi` back to the even pixel *inside* the
    frame rather than clamping it onto the odd edge: every rectangle printed here must
    pass the spec's all-even rule as pasted.
    """
    lo -= lo % 2
    hi += hi % 2
    if hi > limit:
        hi = limit - limit % 2
    return max(0, lo), hi


def content_rect(cols: list[float], rows: list[float], width: int, height: int,
                  *, level: float = LEVEL) -> Rect | None:
    """The picture rectangle, or None when there's no border pattern worth reporting.

    Pure and hand-checkable: the longest run of columns with C[x] >= level, crossed with
    the longest run of rows with R[y] >= level, snapped so both edges land on even pixels
    (libx264 + yuv420p need even crop dimensions).
    """
    if not cols or not rows:
        return None
    cx, cw = _longest_run(cols, level)
    ry, rh = _longest_run(rows, level)
    if cw == 0 or rh == 0:
        return None
    col_fraction = cw / width
    row_fraction = rh / height
    if col_fraction < MIN_FRACTION or row_fraction < MIN_FRACTION:
        return None  # not a border pattern -- e.g. a run of merely dark content
    if col_fraction >= MAX_FRACTION and row_fraction >= MAX_FRACTION:
        return None  # (near-)full frame: no border worth reporting
    x0, x1 = _snap_even(cx, cx + cw, width)
    y0, y1 = _snap_even(ry, ry + rh, height)
    return Rect(x0, y0, x1 - x0, y1 - y0)


def _strip_active(profile: list[float], lo: int, hi: int) -> bool:
    strip = profile[lo:hi]
    return bool(strip) and sum(strip) / len(strip) > ITEM_LEVEL


def _detect(info: MediaInfo, frames: int) -> Layout | None:
    if info.is_image or info.duration <= 0 or info.width <= 0 or info.height <= 0:
        return None
    if info.total_frames < 3:
        return None
    count = min(frames, info.total_frames)
    times = [info.duration * (0.05 + 0.90 * i / (count - 1)) for i in range(count)]

    cols, rows = profiles(info, times)
    content = content_rect(cols, rows, info.width, info.height)
    if content is None:
        return None

    borders = {
        "left": content.x,
        "top": content.y,
        "right": info.width - content.right,
        "bottom": info.height - content.bottom,
    }
    items = {}
    if borders["left"] > 0:
        items["left"] = _strip_active(cols, 0, content.x)
    if borders["top"] > 0:
        items["top"] = _strip_active(rows, 0, content.y)
    if borders["right"] > 0:
        items["right"] = _strip_active(cols, content.right, info.width)
    if borders["bottom"] > 0:
        items["bottom"] = _strip_active(rows, content.bottom, info.height)
    return Layout(content=content, borders=borders, items=items)


def detect(info: MediaInfo, *, frames: int = 12) -> Layout | None:
    """Sample `frames` frames evenly spaced between 5% and 95% of the duration and find
    the content rectangle, or None (including: images, clips too short for 3 samples, no
    border pattern found, or any ffmpeg trouble -- this is a nicety, never a hard failure).
    """
    try:
        return _detect(info, frames)
    except Exception:
        return None
