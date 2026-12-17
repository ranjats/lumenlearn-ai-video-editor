#!/usr/bin/env python3
"""Verify rendered video streams, A/V duration alignment, black frames, and audio levels."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

BLACK_DUR_RE = re.compile(r"black_duration:([0-9]+(?:\.[0-9]+)?)")
MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")


def _safe_float(val: object, default: float = 0.0) -> float:
    try:
        return float(val)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def verify_video(video: Path, expect_audio: bool, allow_black: bool) -> dict:
    """Run ffprobe + blackdetect + volumedetect QA checks on a rendered video."""
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe:
        return {"ok": False, "error": "ffprobe not found on PATH"}

    probe = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries", "format=duration:stream=index,codec_type,codec_name,width,height,duration",
            "-of", "json", str(video),
        ],
        capture_output=True, text=True, timeout=20,
    )
    if probe.returncode != 0:
        return {"ok": False, "error": probe.stderr.strip()}

    data = json.loads(probe.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    fmt_dur = _safe_float(fmt.get("duration"), 0.0)

    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    s_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

    av_delta = None
    if v_streams and a_streams:
        v_dur = _safe_float(v_streams[0].get("duration"), fmt_dur)
        a_dur = _safe_float(a_streams[0].get("duration"), fmt_dur)
        av_delta = round(abs(v_dur - a_dur), 3)

    black_total = None
    mean_vol = None
    max_vol = None
    if ffmpeg:
        b_proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(video), "-vf", "blackdetect=d=0.5:pix_th=0.10", "-an", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120,
        )
        b_log = b_proc.stderr + "\n" + b_proc.stdout
        black_total = round(sum(float(x) for x in BLACK_DUR_RE.findall(b_log)), 3)

        if a_streams:
            a_proc = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", str(video), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                capture_output=True, text=True, timeout=120,
            )
            a_log = a_proc.stderr + "\n" + a_proc.stdout
            m_mean = MEAN_VOL_RE.search(a_log)
            m_max = MAX_VOL_RE.search(a_log)
            mean_vol = float(m_mean.group(1)) if m_mean else None
            max_vol = float(m_max.group(1)) if m_max else None

    checks = {
        "has_video_stream": bool(v_streams),
        "positive_duration": fmt_dur > 0,
        "has_audio_stream": bool(a_streams) if expect_audio else True,
        "av_sync_within_0_5s": (av_delta <= 0.5) if av_delta is not None else True,
        "not_all_black": True if (allow_black or black_total is None or fmt_dur <= 0) else (black_total < fmt_dur * 0.9),
    }
    ok = all(checks.values())

    return {
        "ok": ok,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "file": str(video),
        "duration_seconds": fmt.get("duration"),
        "av_duration_delta_seconds": av_delta,
        "black_duration_seconds": black_total,
        "audio_levels": {"mean_volume_db": mean_vol, "max_volume_db": max_vol},
        "subtitle_stream_count": len(s_streams),
        "checks": checks,
        "streams": streams,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", help="Path to rendered video file.")
    parser.add_argument("--report-out", default=None, help="Optional JSON path to save QA report.")
    parser.add_argument("--no-audio-required", action="store_true", help="Do not require an audio stream.")
    parser.add_argument("--allow-black", action="store_true", help="Allow predominantly black frames.")
    args = parser.parse_args()

    video = Path(args.video).expanduser().resolve()
    if not video.is_file():
        print(json.dumps({"ok": False, "error": "Video file not found"}))
        return 2

    report = verify_video(video, expect_audio=not args.no_audio_required, allow_black=args.allow_black)
    if args.report_out:
        out_path = Path(args.report_out).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["report_path"] = str(out_path)

    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 5


if __name__ == "__main__":
    raise SystemExit(main())
