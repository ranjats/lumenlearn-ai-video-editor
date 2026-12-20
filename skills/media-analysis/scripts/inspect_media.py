#!/usr/bin/env python3
"""Inventory raw footage and reference media inside a LumenLearn workspace."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SUBTITLE_EXTS = {".srt", ".vtt", ".ass"}


def _parse_fps(rate_str: str | None) -> float | None:
    if not rate_str or rate_str == "0/0":
        return None
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else None
        except ValueError:
            return None
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return None


def _media_kind(ext: str) -> str | None:
    low = ext.lower()
    if low in VIDEO_EXTS:
        return "video"
    if low in AUDIO_EXTS:
        return "audio"
    if low in IMAGE_EXTS:
        return "image"
    if low in SUBTITLE_EXTS:
        return "subtitle"
    return None


def _probe_file(file_path: Path, ffprobe: str | None) -> dict:
    stat = file_path.stat()
    kind = _media_kind(file_path.suffix)
    entry: dict = {
        "filename": file_path.name,
        "path": str(file_path),
        "kind": kind,
        "size_bytes": stat.st_size,
        "size_mb": round(stat.st_size / (1024 * 1024), 2),
    }
    if not ffprobe:
        entry["probe_status"] = "NOT_INSTALLED"
        return entry

    cmd = [
        ffprobe, "-v", "error",
        "-show_entries",
        "format=duration,format_name,bit_rate:stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,channels,sample_rate",
        "-of", "json", str(file_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        entry["probe_status"] = "FAIL"
        entry["probe_error"] = proc.stderr.strip()
        return entry

    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    try:
        duration = round(float(fmt["duration"]), 3) if fmt.get("duration") not in (None, "N/A") else None
    except (TypeError, ValueError):
        duration = None

    primary_video = video_streams[0] if video_streams else None
    entry.update({
        "probe_status": "PASS",
        "duration_seconds": duration,
        "resolution": (
            f"{primary_video.get('width')}x{primary_video.get('height')}"
            if primary_video and primary_video.get("width") and primary_video.get("height")
            else None
        ),
        "fps": _parse_fps(
            (primary_video.get("avg_frame_rate") or primary_video.get("r_frame_rate"))
            if primary_video else None
        ),
        "video_codec": primary_video.get("codec_name") if primary_video else None,
        "audio_streams": [
            {
                "index": s.get("index"),
                "codec": s.get("codec_name"),
                "channels": s.get("channels"),
                "sample_rate": s.get("sample_rate"),
            }
            for s in audio_streams
        ],
        "has_audio": bool(audio_streams),
    })
    return entry


def _scan_folder(folder: Path, allowed_kinds: set[str], ffprobe: str | None) -> dict:
    if not folder.is_dir():
        return {"exists": False, "files": []}
    items = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        kind = _media_kind(path.suffix)
        if kind in allowed_kinds:
            item = _probe_file(path, ffprobe)
            item["relative_path"] = str(path.relative_to(folder))
            items.append(item)
    return {"exists": True, "count": len(items), "files": items}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Path to the user-selected video project workspace.")
    parser.add_argument(
        "--kind",
        choices=("all", "footage", "reference", "assets", "music", "sound", "voiceover", "subtitles"),
        default="all",
        help="Which media folder(s) to inventory.",
    )
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    if not workspace.is_dir():
        print(json.dumps({"ok": False, "error": f"Workspace directory not found: {workspace}"}, indent=2))
        return 2

    ffprobe = shutil.which("ffprobe")
    result: dict = {
        "ok": True,
        "workspace": str(workspace),
        "ffprobe_available": bool(ffprobe),
    }
    if args.kind in ("all", "footage"):
        result["raw_footage"] = _scan_folder(workspace / "raw-footage", {"video", "audio"}, ffprobe)
    if args.kind in ("all", "reference"):
        result["reference"] = _scan_folder(workspace / "reference", {"video", "image"}, ffprobe)
    if args.kind in ("all", "assets"):
        result["assets"] = _scan_folder(workspace / "assets", {"image", "video"}, ffprobe)
    if args.kind in ("all", "music"):
        result["music"] = _scan_folder(workspace / "music", {"audio"}, ffprobe)
    if args.kind in ("all", "sound"):
        result["sound"] = _scan_folder(workspace / "sound", {"audio"}, ffprobe)
    if args.kind in ("all", "voiceover"):
        result["voiceover"] = _scan_folder(workspace / "voiceover", {"audio"}, ffprobe)
    if args.kind in ("all", "subtitles"):
        result["subtitles"] = _scan_folder(workspace / "subtitles", {"subtitle"}, None)

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
