"""Border / side-panel detection: `vedit.layout` and its wiring into `vedit probe`."""

from __future__ import annotations

import json
import subprocess
import sys

from vedit.layout import content_rect


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "vedit.cli", *args],
                          capture_output=True, text=True)


# --- content_rect: pure, hand-built profiles -------------------------------------------

def test_content_rect_finds_the_longest_run():
    cols = [0.0] * 10 + [1.0] * 20 + [0.0] * 10   # width 40, run [10, 30)
    rows = [0.0] * 5 + [1.0] * 30 + [0.0] * 5      # height 40, run [5, 35)
    rect = content_rect(cols, rows, 40, 40)
    assert rect is not None
    # cols run is [10, 30) -- already even, untouched. rows run is [5, 35) -- 5 snaps
    # down to 4, 35 snaps up to 36.
    assert (rect.x, rect.y, rect.w, rect.h) == (10, 4, 20, 32)


def test_content_rect_snaps_odd_edges_to_even():
    # Column run 1..1673 inclusive (length 1673) -> x snaps down to 0, right snaps up to 1674.
    cols = [0.0] + [1.0] * 1673 + [0.0] * (1920 - 1674)
    rows = [1.0] * 1080   # full-height run: isolates the column-snapping behaviour
    rect = content_rect(cols, rows, 1920, 1080)
    assert rect is not None
    assert rect.x == 0 and rect.right == 1674


def test_content_rect_stays_even_on_an_odd_sized_frame():
    """A run touching the far edge of an odd-sized frame snaps INWARD, so the printed
    crop still passes the spec's all-even rule (Codex, round five)."""
    cols = [0.0] * 200 + [1.0] * 1081   # width 1281, run [200, 1281)
    rows = [0.0] * 50 + [1.0] * 671     # height 721, run [50, 721)
    rect = content_rect(cols, rows, 1281, 721)
    assert rect is not None
    assert (rect.x, rect.y, rect.right, rect.bottom) == (200, 50, 1280, 720)
    assert rect.w % 2 == 0 and rect.h % 2 == 0


def test_content_rect_none_when_run_covers_almost_the_whole_frame():
    cols = [0.0] + [1.0] * 99   # 99/100 = 99%
    rows = [0.0] + [1.0] * 99
    assert content_rect(cols, rows, 100, 100) is None


def test_content_rect_none_when_run_is_not_a_border_pattern():
    cols = [1.0] * 40 + [0.0] * 60   # 40% -- below the 50% floor
    rows = [1.0] * 100
    assert content_rect(cols, rows, 100, 100) is None


def test_content_rect_none_on_an_all_zero_profile():
    assert content_rect([0.0] * 50, [0.0] * 50, 50, 50) is None


# --- vedit probe, on synthetic fixtures -------------------------------------------------

def test_probe_detects_the_teams_layout(media):
    proc = _cli("probe", str(media.teams), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    layout = data["layout"]
    assert layout is not None
    assert layout["content"] == {"x": 0, "y": 30, "w": 520, "h": 300}
    assert layout["borders"] == {"left": 0, "top": 30, "right": 120, "bottom": 30}
    assert layout["items"]["right"] is True
    assert layout["items"]["bottom"] is True
    assert layout["items"]["top"] is False
    assert "left" not in layout["items"]   # no border on that side -> no entry

    text = _cli("probe", str(media.teams))
    assert text.returncode == 0, text.stderr
    assert '  crop      {"x": 0, "y": 30, "w": 520, "h": 300}' in text.stdout


def test_probe_letterbox_only_reports_borders_without_items(media):
    proc = _cli("probe", str(media.letterbox), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    layout = data["layout"]
    assert layout is not None
    assert layout["content"] == {"x": 0, "y": 30, "w": 520, "h": 300}
    assert layout["borders"] == {"left": 0, "top": 30, "right": 120, "bottom": 30}
    assert not any(layout["items"].values())

    text = _cli("probe", str(media.letterbox))
    assert text.returncode == 0, text.stderr
    assert "small items" not in text.stdout


def test_probe_full_frame_video_has_no_layout(media):
    proc = _cli("probe", str(media.video), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["layout"] is None

    text = _cli("probe", str(media.video))
    assert text.returncode == 0, text.stderr
    assert "  layout" not in text.stdout
    assert "  crop" not in text.stdout


def test_probe_no_layout_flag_skips_detection(media):
    proc = _cli("probe", str(media.teams), "--no-layout")
    assert proc.returncode == 0, proc.stderr
    assert "  layout" not in proc.stdout
    assert "  crop" not in proc.stdout

    proc_json = _cli("probe", str(media.teams), "--no-layout", "--json")
    assert proc_json.returncode == 0, proc_json.stderr
    assert json.loads(proc_json.stdout)["layout"] is None
