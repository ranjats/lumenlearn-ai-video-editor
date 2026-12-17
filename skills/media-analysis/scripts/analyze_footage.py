#!/usr/bin/env python3
"""Detect silence intervals, scene changes, and active keep-segments in raw footage."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")
SCENE_TIME_RE = re.compile(r"lavfi\.scd\.time[:=]\s*([0-9]+(?:\.[0-9]+)?)")
MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")


def _probe_duration_and_audio(path: Path, ffprobe: str) -> tuple[float, bool]:
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    duration = float(data.get("format", {}).get("duration", 0))
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    return duration, has_audio


def _compute_keep_segments(duration: float, silences: list[dict], pad: float, min_keep: float) -> list[dict]:
    if duration <= 0:
        return []
    if not silences:
        return [{"start": 0.0, "end": round(duration, 3), "duration": round(duration, 3)}]

    raw_keeps: list[list[float]] = []
    cursor = 0.0
    for s in silences:
        seg_end = max(cursor, min(duration, s["start"] + pad))
        if seg_end - cursor >= min_keep:
            raw_keeps.append([cursor, seg_end])
        cursor = max(cursor, s["end"] - pad)

    if duration - cursor >= min_keep:
        raw_keeps.append([cursor, duration])

    # Merge overlapping or tiny-gap segments
    merged: list[list[float]] = []
    for start, end in raw_keeps:
        if merged and start - merged[-1][1] <= 0.15:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    if not merged:
        return [{"start": 0.0, "end": round(duration, 3), "duration": round(duration, 3)}]

    return [
        {"start": round(s, 3), "end": round(e, 3), "duration": round(e - s, 3)}
        for s, e in merged
    ]


def analyze_footage(path: Path, silence_noise: str, silence_min: float, pad: float, min_keep: float) -> dict:
    """Analyze a raw footage file for silence intervals, scene cuts, and active keep-segments."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Both ffmpeg and ffprobe must be installed on PATH.")

    duration, has_audio = _probe_duration_and_audio(path, ffprobe)
    silences: list[dict] = []
    mean_vol = None
    max_vol = None

    if has_audio:
        a_proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-i", str(path),
                "-af", f"silencedetect=noise={silence_noise}:d={silence_min},volumedetect",
                "-vn", "-f", "null", "-",
            ],
            capture_output=True, text=True, timeout=180,
        )
        a_log = a_proc.stderr + "\n" + a_proc.stdout
        pending_start: float | None = None
        for line in a_log.splitlines():
            m_start = SILENCE_START_RE.search(line)
            if m_start:
                pending_start = float(m_start.group(1))
                continue
            m_end = SILENCE_END_RE.search(line)
            if m_end:
                end_t = float(m_end.group(1))
                dur_t = float(m_end.group(2))
                start_t = pending_start if pending_start is not None else max(0.0, end_t - dur_t)
                silences.append({"start": round(start_t, 3), "end": round(end_t, 3), "duration": round(dur_t, 3)})
                pending_start = None
        if pending_start is not None and duration > pending_start:
            silences.append({
                "start": round(pending_start, 3),
                "end": round(duration, 3),
                "duration": round(duration - pending_start, 3),
            })
        m_mean = MEAN_VOL_RE.search(a_log)
        m_max = MAX_VOL_RE.search(a_log)
        mean_vol = float(m_mean.group(1)) if m_mean else None
        max_vol = float(m_max.group(1)) if m_max else None

    v_proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path), "-vf", "scdet=threshold=12,metadata=print", "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=180,
    )
    v_log = v_proc.stderr + "\n" + v_proc.stdout
    scene_cuts = sorted({round(float(m), 3) for m in SCENE_TIME_RE.findall(v_log)})
    keep_segments = _compute_keep_segments(duration, silences, pad, min_keep)

    return {
        "ok": True,
        "footage_path": str(path),
        "duration_seconds": round(duration, 3),
        "has_audio": has_audio,
        "audio_stats": {"mean_volume_db": mean_vol, "max_volume_db": max_vol},
        "silent_intervals": silences,
        "scene_change_timestamps": scene_cuts,
        "keep_segments": keep_segments,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to the raw footage file.")
    parser.add_argument("--silence-noise", default="-32dB", help="Silence threshold in dB (default: -32dB).")
    parser.add_argument("--silence-min", type=float, default=0.6, help="Minimum silence duration in seconds.")
    parser.add_argument("--pad", type=float, default=0.12, help="Padding in seconds kept around speech edges.")
    parser.add_argument("--min-keep", type=float, default=0.4, help="Minimum kept segment duration in seconds.")
    parser.add_argument("--out", default=None, help="Optional path to write analysis JSON.")
    args = parser.parse_args()

    in_path = Path(args.input).expanduser().resolve()
    if not in_path.is_file():
        print(json.dumps({"ok": False, "error": f"Input file not found: {in_path}"}, indent=2))
        return 2

    try:
        report = analyze_footage(in_path, args.silence_noise, args.silence_min, args.pad, args.min_keep)
        if args.out:
            out_path = Path(args.out).expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            report["output_path"] = str(out_path)
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
