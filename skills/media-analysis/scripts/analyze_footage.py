#!/usr/bin/env python3
"""Detect silence intervals, scene changes, and active keep-segments in raw footage."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
from pathlib import Path

SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")
SCENE_TIME_RE = re.compile(r"lavfi\.scd\.time[:=]\s*([0-9]+(?:\.[0-9]+)?)")
MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
YAVG_RE = re.compile(r"YAVG[:=]\s*([0-9]+(?:\.[0-9]+)?)")
YLOW_RE = re.compile(r"YLOW[:=]\s*([0-9]+(?:\.[0-9]+)?)")
YHIGH_RE = re.compile(r"YHIGH[:=]\s*([0-9]+(?:\.[0-9]+)?)")
SATAVG_RE = re.compile(r"SATAVG[:=]\s*([0-9]+(?:\.[0-9]+)?)")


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
    resolved_noise = silence_noise

    if has_audio:
        vdet = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
            capture_output=True, text=True, timeout=180,
        )
        vdet_log = vdet.stderr + "\n" + vdet.stdout
        m_mean = MEAN_VOL_RE.search(vdet_log)
        m_max = MAX_VOL_RE.search(vdet_log)
        mean_vol = float(m_mean.group(1)) if m_mean else None
        max_vol = float(m_max.group(1)) if m_max else None

        if silence_noise == "auto":
            if mean_vol is not None:
                thresh = max(-38.0, min(-20.0, mean_vol - 10.0))
                resolved_noise = f"{thresh:.1f}dB"
            else:
                resolved_noise = "-30dB"

        a_proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-i", str(path),
                "-af", f"silencedetect=noise={resolved_noise}:d={silence_min}",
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

    v_proc = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-i", str(path),
            "-vf", "scdet=threshold=12,metadata=print,fps=1,signalstats,metadata=print",
            "-an", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=180,
    )
    v_log = v_proc.stderr + "\n" + v_proc.stdout
    scene_cuts = sorted({round(float(m), 3) for m in SCENE_TIME_RE.findall(v_log)})
    y_vals = [float(v) for v in YAVG_RE.findall(v_log)]
    y_lows = [float(v) for v in YLOW_RE.findall(v_log)]
    y_highs = [float(v) for v in YHIGH_RE.findall(v_log)]
    sat_vals = [float(v) for v in SATAVG_RE.findall(v_log)]
    spread_vals = [h - l for h, l in zip(y_highs, y_lows) if h >= l]
    keep_segments = _compute_keep_segments(duration, silences, pad, min_keep)

    return {
        "ok": True,
        "footage_path": str(path),
        "duration_seconds": round(duration, 3),
        "has_audio": has_audio,
        "silence_threshold_used": resolved_noise if has_audio else None,
        "audio_stats": {"mean_volume_db": mean_vol, "max_volume_db": max_vol},
        "visual_stats": {
            "avg_luma": round(statistics.mean(y_vals), 2) if y_vals else None,
            "luma_spread": round(statistics.mean(spread_vals), 2) if spread_vals else None,
            "avg_saturation": round(statistics.mean(sat_vals), 2) if sat_vals else None,
        },
        "silent_intervals": silences,
        "scene_change_timestamps": scene_cuts,
        "keep_segments": keep_segments,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to the raw footage file.")
    parser.add_argument("--silence-noise", default="auto",
                        help="Silence threshold in dB or 'auto' (adaptive from mean_volume, default: auto).")
    parser.add_argument("--silence-min", type=float, default=0.45,
                        help="Minimum silence duration in seconds (default: 0.45).")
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
