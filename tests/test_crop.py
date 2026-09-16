"""The top-level `crop` key.

Cuts and speed ramps keep running on the full source; the crop is applied once in
the finishing pass, before the drawtext overlays. Slides are rendered at the full
source size with their content confined to the crop rectangle, so the concat
stream-copy still matches and the finishing crop cuts that region back out.

The source is 640x360 at 30fps for 30s and the crop is 400x280 at (100, 40), so
every expected number below is derivable by hand.
"""

from __future__ import annotations

import pytest

from util import (FPS, chapters_of, duration, frames, loudness, pixel,
                  region_mean, render, resolution, run_vedit)

CROP = {"x": 100, "y": 40, "w": 400, "h": 280}
SIZE = (400, 280)


def _band(path, at, position):
    """Mean brightness of the strip a label of that position is drawn into."""
    width, height = resolution(path)
    top, bottom = {"top": (20, 55), "bottom": (height - 55, height - 20)}[position]
    return region_mean(path, at, width // 2 - 70, top, width // 2 + 70, bottom)


def test_a_crop_resizes_the_frame_and_leaves_the_timing_alone(tmp_path, media):
    out = render(tmp_path, media.video, {"crop": CROP})
    assert resolution(out) == SIZE
    assert duration(out) == pytest.approx(30.0, abs=0.02)
    assert frames(out) == 30 * FPS


def test_the_output_pixels_come_from_the_crop_rectangle(tmp_path, media):
    """Corner for corner against the source at the same instant.

    The crop re-encodes, so codec noise is allowed for; anything more than that
    means the rectangle landed somewhere else.
    """
    out = render(tmp_path, media.video, {"crop": CROP}, name="pixels.mp4")
    for (out_x, out_y), (src_x, src_y) in (((0, 0), (100, 40)), ((399, 279), (499, 319))):
        got = pixel(out, 5.0, out_x, out_y)
        want = pixel(media.video, 5.0, src_x, src_y)
        assert all(abs(a - b) <= 10 for a, b in zip(got, want)), (
            f"output ({out_x},{out_y}) is {got}, source ({src_x},{src_y}) is {want}"
        )


def test_a_crop_composes_with_cuts_and_speed_ramps(tmp_path, media):
    """30s - 5s cut - 2.5s saved by the 2x ramp = 22.5s, still cropped."""
    out = render(tmp_path, media.video, {
        "crop": CROP,
        "cuts": [["0:00", "0:05"]],
        "speed": [{"range": ["0:20", "0:25"], "factor": 2}],
    }, name="edits.mp4")
    assert resolution(out) == SIZE
    assert duration(out) == pytest.approx(22.5, abs=0.02)
    assert frames(out) == round(22.5 * FPS)


def test_an_image_slide_is_letterboxed_inside_the_crop(tmp_path, media):
    """The 900x900 image fits the 400x280 view by height: a 280x280 panel at x 60-340.

    x=370 is the discriminating sample. Letterboxed against the 640x360 SOURCE
    instead, the panel would be 360x360 at source x 140-500, which the crop shows
    at output x 40-400 — still dark at x=10, still green at x=200, but green at
    x=370 where the correctly sized slide has background.
    """
    out = render(tmp_path, media.video,
                 {"crop": CROP,
                  "slides": [{"at": "0:10", "image": str(media.image), "seconds": 3}]},
                 name="image.mp4")
    assert resolution(out) == SIZE
    assert duration(out) == pytest.approx(33.0, abs=0.02)

    centre = pixel(out, 11.5, 200, 140)
    assert centre[1] > centre[0] + 20 and centre[1] > centre[2] + 20, \
        f"expected the green image in the centre, got {centre}"
    for x in (10, 370):
        edge = pixel(out, 11.5, x, 140)
        assert max(edge) < 24, f"expected a dark pillarbox at x={x}, got {edge}"


def test_a_text_slide_fills_the_whole_cropped_frame(tmp_path, media):
    """Both corners of the cropped frame must be the slide's own background.

    That is only true if the crop landed on the slide's colour source rather than
    on the padding that carries it up to the source size.
    """
    out = render(tmp_path, media.video,
                 {"crop": CROP,
                  "slides": [{"at": "0:10", "text": "Part 2", "background": "red",
                              "seconds": 3}]},
                 name="text.mp4")
    assert resolution(out) == SIZE
    for x, y in ((2, 2), (397, 277)):
        r, g, b = pixel(out, 11.5, x, y)
        assert r > 200 and g < 40 and b < 40, f"({x},{y}) is {(r, g, b)}, expected red"


def test_a_caption_is_positioned_against_the_cropped_frame(tmp_path, media):
    """The label's margin is measured from the bottom of the VIEW, not the source."""
    plain = render(tmp_path, media.video, {"crop": CROP}, name="cap-plain.mp4")
    out = render(tmp_path, media.video,
                 {"crop": CROP,
                  "text": [{"range": ["0:05", "0:15"], "text": "cropped caption"}]},
                 name="cap-text.mp4")
    assert resolution(out) == SIZE

    inside = _band(plain, 10.0, "bottom") - _band(out, 10.0, "bottom")
    after = abs(_band(plain, 20.0, "bottom") - _band(out, 20.0, "bottom"))
    assert inside > 20, f"no label box in the cropped bottom band ({inside:.1f})"
    assert after < 3, f"the picture changed after the window closed ({after:.1f})"


def test_a_contents_card_and_chapters_survive_a_crop(tmp_path, media):
    """5s card + 30s footage, and the chapter list the CLI prints is unaffected."""
    out = tmp_path / "toc.mp4"
    proc = run_vedit(tmp_path, media.video, {
        "crop": CROP,
        "chapters": [{"at": "0:00", "title": "Start"}, {"at": "0:15", "title": "Middle"}],
        "toc_card": {"seconds": 5},
    }, out)
    assert proc.returncode == 0, f"vedit failed:\n{proc.stdout}\n{proc.stderr}"

    assert resolution(out) == SIZE
    assert duration(out) == pytest.approx(35.0, abs=0.05)
    assert [title for _, title in chapters_of(out)] == ["Contents", "Start", "Middle"]
    printed = [line.strip() for line in proc.stderr.splitlines()]
    for line in ("0:00 Contents", "0:05 Start", "0:20 Middle"):
        assert line in printed, f"missing {line!r} in:\n{proc.stderr}"

    corner = pixel(out, 2.0, 2, 2)
    assert max(corner) < 24, f"expected a black card corner, got {corner}"
    assert region_mean(out, 2.0, 100, 90, 300, 190) > 3, "no text on the contents card"


def test_a_crop_and_audio_normalisation_share_the_finishing_pass(tmp_path, media):
    out = render(tmp_path, media.video,
                 {"crop": CROP, "audio": {"normalize": "ebu", "target": -16}},
                 name="audio.mp4")
    assert resolution(out) == SIZE
    assert loudness(out) == pytest.approx(-16.0, abs=1.0)


def test_the_plan_names_the_crop_and_the_resulting_size(tmp_path, media):
    proc = run_vedit(tmp_path, media.video, {"crop": CROP}, tmp_path / "dry.mp4", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "crop       x 100 y 40 w 400 h 280   (640x360 -> 400x280)" in proc.stderr
    assert "(the spec requests no changes)" not in proc.stderr, \
        "a crop is a change, so the no-changes note must not appear"


def test_a_full_frame_crop_is_accepted(tmp_path, media):
    """Harmless, and refusing it would make a pasted probe result a special case."""
    proc = run_vedit(tmp_path, media.video,
                     {"crop": {"x": 0, "y": 0, "w": 640, "h": 360}},
                     tmp_path / "full.mp4", "--dry-run")
    assert proc.returncode == 0, proc.stderr
