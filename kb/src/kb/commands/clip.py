"""`kb clip search|fetch|sheet` — runtime YouTube meme reaction clips."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from kb.clips import ClipClient, ClipError
from kb.commands._helpers import emit
from kb.config import Config

clip_app = typer.Typer(
    name="clip",
    help="Meme video clips from YouTube (yt-dlp + ffmpeg), runtime-only like Giphy.",
    no_args_is_help=True,
)


def _client() -> ClipClient:
    cfg = Config()
    return ClipClient(cache_dir=cfg.assets_dir / ".clip_cache")


@clip_app.command("search")
def search_command(
    query: Annotated[str, typer.Option("--query", help="e.g. 'wait that's illegal meme'")],
    limit: Annotated[int, typer.Option("--limit")] = 5,
    max_duration: Annotated[
        float, typer.Option("--max-duration", help="Skip results longer than N seconds (0 = no limit)")
    ] = 60,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    try:
        hits = _client().search(query, limit=limit, max_duration=max_duration or None)
    except ClipError as e:
        raise typer.BadParameter(str(e)) from e
    emit({"query": query, "count": len(hits), "results": [h.to_dict() for h in hits]}, as_json=as_json)


@clip_app.command("fetch")
def fetch_command(
    ref: Annotated[str, typer.Option("--ref", help="YouTube URL or video id")],
    out: Annotated[Path, typer.Option("--out", help="Output .mp4 (put it in video/public/assets/)")],
    start: Annotated[float | None, typer.Option("--start", help="Trim start, seconds")] = None,
    end: Annotated[float | None, typer.Option("--end", help="Trim end, seconds")] = None,
    max_height: Annotated[int, typer.Option("--max-height")] = 720,
    mute: Annotated[bool, typer.Option("--mute", help="Drop the clip's audio")] = False,
    sheet: Annotated[
        bool, typer.Option("--sheet", help="Also write <out>.sheet.jpg: a frame every 0.5s, timestamped")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    client = _client()
    try:
        path = client.fetch(ref, out=out, start=start, end=end, max_height=max_height, mute=mute)
        sheet_path = client.contact_sheet(path, out=out.with_suffix(".sheet.jpg")) if sheet else None
    except ClipError as e:
        raise typer.BadParameter(str(e)) from e
    emit(
        {
            "ref": ref,
            "output_path": str(path.resolve()),
            "file_size_bytes": path.stat().st_size,
            "sheet_path": str(sheet_path.resolve()) if sheet_path else None,
        },
        as_json=as_json,
    )


@clip_app.command("subs")
def subs_command(
    ref: Annotated[str, typer.Option("--ref", help="YouTube URL or video id")],
    lang: Annotated[str, typer.Option("--lang")] = "en",
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Word-level caption timings, to trim a clip to its punchline."""
    try:
        words = _client().subs(ref, lang=lang)
    except ClipError as e:
        raise typer.BadParameter(str(e)) from e
    emit({"ref": ref, "count": len(words), "words": words}, as_json=as_json)


@clip_app.command("sheet")
def sheet_command(
    clip: Annotated[Path, typer.Option("--clip", help="Local video file")],
    out: Annotated[Path, typer.Option("--out", help="Output .jpg")],
    every: Annotated[float, typer.Option("--every", help="Seconds between frames")] = 0.5,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Contact sheet of a clip, to pick --start/--end by eye."""
    try:
        path = _client().contact_sheet(clip, out=out, every=every)
    except ClipError as e:
        raise typer.BadParameter(str(e)) from e
    emit({"clip": str(clip), "sheet_path": str(path.resolve())}, as_json=as_json)
