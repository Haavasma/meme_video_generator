"""Runtime YouTube meme clip search + fetch (yt-dlp + ffmpeg).

Reaction clips ("wait, that's illegal", "visible confusion", coffin dance...)
live on YouTube, not in a stable API. Like Giphy, clips are runtime-only: the
skill searches, picks a short source, fetches a trimmed, Remotion-safe MP4
(H.264 + AAC, even dimensions, yuv420p) into `video/public/assets/`, and
references it with `<OffthreadVideo src={staticFile(...)}>`.

Both tools are external binaries (`yt-dlp`, `ffmpeg`) so the kb venv stays
lean. Install: `uv tool install yt-dlp` and your OS ffmpeg package.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import subprocess  # nosec B404 - fixed argv lists, no shell
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

Runner = Callable[[Sequence[str]], str]


def _default_runner(argv: Sequence[str]) -> str:
    proc = subprocess.run(  # nosec B603 - argv list, no shell
        list(argv), check=False, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise ClipError(f"{argv[0]} failed ({proc.returncode}): {proc.stderr.strip()[-800:]}")
    return proc.stdout


class ClipError(RuntimeError):
    """yt-dlp / ffmpeg missing or failed."""


@dataclass(frozen=True)
class ClipHit:
    id: str
    title: str
    url: str
    duration: float | None
    channel: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise ClipError(
            f"{binary} not found on PATH "
            "(install: `uv tool install yt-dlp` / your OS ffmpeg package)"
        )
    return path


def _video_url(ref: str) -> str:
    """Accept a full URL or a bare 11-char YouTube id."""
    if ref.startswith(("http://", "https://")):
        return ref
    return f"https://www.youtube.com/watch?v={ref}"


def parse_json3(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten a YouTube json3 caption doc into timed words."""
    words: list[dict[str, Any]] = []
    for ev in doc.get("events", []):
        t0 = ev.get("tStartMs", 0)
        for seg in ev.get("segs") or []:
            text = (seg.get("utf8") or "").strip()
            if not text:
                continue
            words.append({"start": round((t0 + seg.get("tOffsetMs", 0)) / 1000, 2), "text": text})
    for i, w in enumerate(words):
        w["end"] = words[i + 1]["start"] if i + 1 < len(words) else None
    return words


class ClipClient:
    """Search YouTube for meme clips and fetch trimmed, Remotion-safe MP4s."""

    def __init__(
        self,
        *,
        cache_dir: Path,
        runner: Runner | None = None,
        ytdlp: str = "yt-dlp",
        ffmpeg: str = "ffmpeg",
    ) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache = cache_dir
        self._run = runner or _default_runner
        self._ytdlp = ytdlp
        self._ffmpeg = ffmpeg
        self._check_bins = runner is None

    def _bin(self, name: str) -> str:
        return _require(name) if self._check_bins else name

    def search(self, query: str, *, limit: int = 5, max_duration: float | None = 60) -> list[ClipHit]:
        """Top YouTube results for `query`, shortest-first-friendly (filters by max_duration)."""
        # Over-fetch so the duration filter still leaves `limit` hits.
        n = limit * 3 if max_duration else limit
        out = self._run(
            [
                self._bin(self._ytdlp),
                "--flat-playlist",
                "--no-warnings",
                "--dump-json",
                f"ytsearch{n}:{query}",
            ]
        )
        hits: list[ClipHit] = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            dur = d.get("duration")
            if max_duration and dur is not None and float(dur) > max_duration:
                continue
            hits.append(
                ClipHit(
                    id=d["id"],
                    title=d.get("title") or "",
                    url=d.get("url") or _video_url(d["id"]),
                    duration=float(dur) if dur is not None else None,
                    channel=d.get("channel") or d.get("uploader"),
                )
            )
            if len(hits) >= limit:
                break
        return hits

    def fetch(
        self,
        ref: str,
        *,
        out: Path,
        start: float | None = None,
        end: float | None = None,
        max_height: int = 720,
        mute: bool = False,
    ) -> Path:
        """Download `ref` (cached), trim to [start, end] and re-encode to `out` (.mp4)."""
        url = _video_url(ref)
        key = hashlib.sha1(f"{url}|{max_height}".encode(), usedforsecurity=False).hexdigest()[:16]
        src = self._cache / f"{key}.mp4"
        if not src.exists():
            self._run(
                [
                    self._bin(self._ytdlp),
                    "--no-warnings",
                    "--no-playlist",
                    "-f",
                    f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}]/b",
                    "--merge-output-format",
                    "mp4",
                    "-o",
                    str(src),
                    url,
                ]
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        argv: list[str] = [self._bin(self._ffmpeg), "-y", "-loglevel", "error"]
        if start is not None:
            argv += ["-ss", f"{start:.3f}"]
        argv += ["-i", str(src)]
        if end is not None:
            argv += ["-t", f"{max(0.05, end - (start or 0.0)):.3f}"]
        argv += [
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
        ]
        argv += ["-an"] if mute else ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
        argv.append(str(out))
        self._run(argv)
        return out

    def subs(self, ref: str, *, lang: str = "en") -> list[dict[str, Any]]:
        """Word-level captions (YouTube auto-subs) as [{start, end, text}] in seconds.

        Use these to trim a clip to the exact punchline ("wait, that's illegal").
        """
        url = _video_url(ref)
        key = hashlib.sha1(f"{url}|subs|{lang}".encode(), usedforsecurity=False).hexdigest()[:16]
        stem = self._cache / f"{key}.subs"
        found = sorted(self._cache.glob(f"{stem.name}*.json3"))
        if not found:
            self._run(
                [
                    self._bin(self._ytdlp),
                    "--no-warnings",
                    "--no-playlist",
                    "--skip-download",
                    "--write-subs",
                    "--write-auto-subs",
                    "--sub-langs",
                    f"{lang}.*,{lang}",
                    "--sub-format",
                    "json3",
                    "-o",
                    str(stem),
                    url,
                ]
            )
            found = sorted(self._cache.glob(f"{stem.name}*.json3"))
        if not found:
            raise ClipError(f"no {lang} captions for {url}")
        # Prefer manual subs ("<stem>.en.json3") over auto/orig variants.
        found.sort(key=lambda p: (len(p.name), p.name))
        return parse_json3(json.loads(found[0].read_text(encoding="utf-8")))

    def contact_sheet(self, clip: Path, *, out: Path, every: float = 0.5, cols: int = 6) -> Path:
        """Tile a frame every `every` seconds into one image so an agent can pick trim points.

        Each tile is stamped with its timestamp (seconds from clip start).
        """
        fps = 1.0 / every
        rows = cols
        try:
            dur = float(
                self._run(
                    [
                        self._bin("ffprobe"),
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "csv=p=0",
                        str(clip),
                    ]
                ).strip()
            )
            rows = max(1, math.ceil(dur * fps / cols))
        except (ClipError, ValueError):
            pass
        self._run(
            [
                self._bin(self._ffmpeg),
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(clip),
                "-vf",
                (
                    f"fps={fps},scale=320:-2,"
                    "drawtext=text='%{pts\\:hms}':x=6:y=6:fontsize=22:"
                    "fontcolor=yellow:box=1:boxcolor=black@0.6,"
                    f"tile={cols}x{rows}"
                ),
                "-frames:v",
                "1",
                str(out),
            ]
        )
        return out
