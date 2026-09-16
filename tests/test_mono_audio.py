"""Mono audio through the lossless intermediate.

auto-editor 29.3.1 corrupts mono audio when asked for pcm_s16le or flac: the
output is the first half of the sound at half speed with every sample doubled.
Teams records mono, and every finishing-pass feature (chapters, captions, a crop,
the contents card) routes through that intermediate, so a 440 Hz fixture came out
as a 220 Hz one. Nothing else in the suite listens for pitch, which is how it
passed. These tests do.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from util import duration, loudness, render


def band_level(path: Path, hz: float) -> float:
    """Mean level in dB of the audio within a narrow band around `hz`."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path),
         "-af", f"bandpass=f={hz}:width_type=o:w=0.3,volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    match = re.search(r"mean_volume:\s*(-?[\d.]+) dB", proc.stderr)
    assert match, f"no volumedetect summary:\n{proc.stderr[-600:]}"
    return float(match.group(1))


def channels_of(path: Path) -> int:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=channels", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return int(proc.stdout.strip())


def assert_tone_at_440(path: Path) -> None:
    """The fixture's tone is at 440 Hz; the corrupted version lands at 220 Hz."""
    at_440, at_220 = band_level(path, 440), band_level(path, 220)
    assert at_440 > at_220 + 15, (
        f"the tone is no longer at 440 Hz: {at_440:.1f} dB in the 440 band vs "
        f"{at_220:.1f} dB in the 220 band"
    )


def test_the_fixture_is_mono(media):
    assert channels_of(media.video) == 1


@pytest.mark.parametrize("spec", [
    pytest.param({"chapters": [{"at": "0:00", "title": "A"}]}, id="chapters"),
    pytest.param({"text": [{"range": ["0:01", "0:03"], "text": "hi"}]}, id="caption"),
    pytest.param({"slides": [{"at": "0:05", "text": "Break", "seconds": 2}]}, id="slide"),
    pytest.param({"cuts": [["0:00", "0:02"]],
                  "chapters": [{"at": "0:02", "title": "A"}],
                  "toc_card": True}, id="cut-chapters-toc"),
])
def test_mono_audio_survives_the_lossless_intermediate(tmp_path, media, spec):
    out = render(tmp_path, media.video, spec)
    assert_tone_at_440(out)
    assert channels_of(out) == 1, "a mono source should come back mono"


def test_mono_normalisation_measures_the_folded_signal(tmp_path, media):
    """Dual-mono stereo meters 3 dB hot; the gain must be computed on the downmix."""
    out = render(tmp_path, media.quiet, {
        "chapters": [{"at": "0:00", "title": "A"}],
        "audio": {"normalize": "ebu", "target": -16},
    })
    assert_tone_at_440(out)
    assert loudness(out) == pytest.approx(-16.0, abs=1.5)
    assert duration(out) == pytest.approx(duration(media.quiet), abs=0.05)
