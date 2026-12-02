"""Unit tests for ClipClient with a fake subprocess runner."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from kb.clips import ClipClient


class FakeRunner:
    def __init__(self, stdout: str = "") -> None:
        self.calls: list[list[str]] = []
        self.stdout = stdout

    def __call__(self, argv: Sequence[str]) -> str:
        argv = list(argv)
        self.calls.append(argv)
        # Simulate yt-dlp / ffmpeg writing their output file.
        if "-o" in argv:
            Path(argv[argv.index("-o") + 1]).write_bytes(b"src")
        elif argv[0] == "ffmpeg":
            Path(argv[-1]).write_bytes(b"out")
        return self.stdout


def _line(id_: str, dur: float | None, title: str = "t") -> str:
    return json.dumps({"id": id_, "title": title, "duration": dur, "channel": "c"})


@pytest.mark.unit
def test_search_filters_long_results_and_limits(tmp_path: Path) -> None:
    out = "\n".join([_line("a", 6), _line("b", 300), _line("c", None), _line("d", 12)])
    r = FakeRunner(out)
    hits = ClipClient(cache_dir=tmp_path, runner=r).search("nice", limit=2, max_duration=60)
    assert [h.id for h in hits] == ["a", "c"]
    assert r.calls[0][-1] == "ytsearch6:nice"
    assert hits[0].url == "https://www.youtube.com/watch?v=a"


@pytest.mark.unit
def test_fetch_downloads_once_and_trims(tmp_path: Path) -> None:
    r = FakeRunner()
    c = ClipClient(cache_dir=tmp_path / "cache", runner=r)
    out = tmp_path / "assets" / "nice.mp4"
    c.fetch("lg5WKsVnEA4", out=out, start=1.0, end=3.5)
    c.fetch("lg5WKsVnEA4", out=out, start=0.5, end=2.0)
    ytdlp_calls = [a for a in r.calls if a[0] == "yt-dlp"]
    ffmpeg_calls = [a for a in r.calls if a[0] == "ffmpeg"]
    assert len(ytdlp_calls) == 1, "source is cached"
    assert ytdlp_calls[0][-1] == "https://www.youtube.com/watch?v=lg5WKsVnEA4"
    first = ffmpeg_calls[0]
    assert first[first.index("-ss") + 1] == "1.000"
    assert first[first.index("-t") + 1] == "2.500"
    assert "libx264" in first and "aac" in first
    assert out.exists()


@pytest.mark.unit
def test_fetch_mute_drops_audio(tmp_path: Path) -> None:
    r = FakeRunner()
    ClipClient(cache_dir=tmp_path, runner=r).fetch(
        "https://youtu.be/x", out=tmp_path / "x.mp4", mute=True
    )
    ff = r.calls[-1]
    assert "-an" in ff and "aac" not in ff and "-ss" not in ff


@pytest.mark.unit
def test_parse_json3_word_timings() -> None:
    from kb.clips import parse_json3

    doc = {
        "events": [
            {"tStartMs": 8960, "segs": [{"utf8": "wait"}, {"utf8": " that's", "tOffsetMs": 300}]},
            {"tStartMs": 9800, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 10000, "segs": [{"utf8": "illegal"}]},
        ]
    }
    words = parse_json3(doc)
    assert [(w["start"], w["text"]) for w in words] == [(8.96, "wait"), (9.26, "that's"), (10.0, "illegal")]
    assert words[0]["end"] == 9.26 and words[-1]["end"] is None
