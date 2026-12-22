#!/usr/bin/env python3
"""Analyze a reference video or image to extract quantitative editing style metrics."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
SCENE_TIME_RE = re.compile(r"lavfi\.scd\.time[:=]\s*([0-9]+(?:\.[0-9]+)?)")
MAFD_RE = re.compile(r"lavfi\.scd\.mafd[:=]\s*([0-9]+(?:\.[0-9]+)?)")
MEAN_VOL_RE = re.compile(r"mean_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
MAX_VOL_RE = re.compile(r"max_volume:\s*([-+]?[0-9]+(?:\.[0-9]+)?)\s*dB")
SILENCE_DUR_RE = re.compile(r"silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")
YAVG_RE = re.compile(r"YAVG[:=]\s*([0-9]+(?:\.[0-9]+)?)")
YLOW_RE = re.compile(r"YLOW[:=]\s*([0-9]+(?:\.[0-9]+)?)")
YHIGH_RE = re.compile(r"YHIGH[:=]\s*([0-9]+(?:\.[0-9]+)?)")
SATAVG_RE = re.compile(r"SATAVG[:=]\s*([0-9]+(?:\.[0-9]+)?)")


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


def _aspect_label(width: int | None, height: int | None) -> str | None:
    if not width or not height:
        return None
    ratio = width / height
    if abs(ratio - (16 / 9)) < 0.08:
        return "16:9"
    if abs(ratio - (9 / 16)) < 0.08:
        return "9:16"
    if abs(ratio - 1.0) < 0.08:
        return "1:1"
    if abs(ratio - (4 / 5)) < 0.08:
        return "4:5"
    return f"{width}:{height}"


def _probe_basic(path: Path, ffprobe: str) -> dict:
    proc = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate",
            "-of", "json", str(path),
        ],
        capture_output=True, text=True, timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = round(float(fmt["duration"]), 3) if fmt.get("duration") not in (None, "N/A") else None
    except (TypeError, ValueError):
        duration = None
    width = v_stream.get("width") if v_stream else None
    height = v_stream.get("height") if v_stream else None
    fps = _parse_fps(
        (v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate")) if v_stream else None
    )
    return {
        "duration_seconds": duration,
        "width": width,
        "height": height,
        "aspect_ratio": _aspect_label(width, height),
        "fps": fps,
        "has_audio": a_stream is not None,
    }


def _analyze_video_metrics(path: Path, ffmpeg: str, duration: float | None, has_audio: bool) -> dict:
    # Scene cuts via scdet + visual stats sampled at 1 fps
    v_proc = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-i", str(path),
            "-vf", "scdet=threshold=5,metadata=print,fps=1,signalstats,metadata=print",
            "-an", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=120,
    )
    v_log = v_proc.stderr + "\n" + v_proc.stdout
    cut_times = sorted({round(float(m), 3) for m in SCENE_TIME_RE.findall(v_log)})
    mafd_vals = [float(v) for v in MAFD_RE.findall(v_log)]
    avg_mafd = round(statistics.mean(mafd_vals), 2) if mafd_vals else None
    y_vals = [float(v) for v in YAVG_RE.findall(v_log)]
    y_lows = [float(v) for v in YLOW_RE.findall(v_log)]
    y_highs = [float(v) for v in YHIGH_RE.findall(v_log)]
    sat_vals = [float(v) for v in SATAVG_RE.findall(v_log)]
    spread_vals = [h - l for h, l in zip(y_highs, y_lows) if h >= l]

    shot_count = len(cut_times) + 1
    avg_shot = round(duration / shot_count, 2) if duration and shot_count > 0 else None
    cuts_per_min = round((len(cut_times) / duration) * 60.0, 2) if duration and duration > 0 else None

    if avg_shot is None:
        pacing = "medium"
    elif avg_shot < 3.0 or (avg_mafd is not None and avg_mafd >= 6.0):
        pacing = "fast"
    elif avg_shot <= 7.0 or (avg_mafd is not None and avg_mafd >= 2.5):
        pacing = "medium"
    else:
        pacing = "slow"

    audio_info: dict = {"has_audio": has_audio}
    if has_audio:
        a_proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-i", str(path),
                "-af", "volumedetect,silencedetect=noise=-35dB:d=0.5",
                "-vn", "-f", "null", "-",
            ],
            capture_output=True, text=True, timeout=120,
        )
        a_log = a_proc.stderr + "\n" + a_proc.stdout
        mean_m = MEAN_VOL_RE.search(a_log)
        max_m = MAX_VOL_RE.search(a_log)
        sil_total = sum(float(x) for x in SILENCE_DUR_RE.findall(a_log))
        audio_info.update({
            "mean_volume_db": float(mean_m.group(1)) if mean_m else None,
            "max_volume_db": float(max_m.group(1)) if max_m else None,
            "silence_ratio": round(min(1.0, sil_total / duration), 3) if duration and duration > 0 else None,
        })

    return {
        "scene_cut_timestamps": cut_times,
        "scene_cut_count": len(cut_times),
        "cuts_per_minute": cuts_per_min,
        "avg_shot_duration_seconds": avg_shot,
        "pacing": pacing,
        "avg_motion_energy": avg_mafd,
        "visual_stats": {
            "avg_luma": round(statistics.mean(y_vals), 2) if y_vals else None,
            "luma_spread": round(statistics.mean(spread_vals), 2) if spread_vals else None,
            "avg_saturation": round(statistics.mean(sat_vals), 2) if sat_vals else None,
        },
        "audio_profile": audio_info,
    }


def _extract_sample_frames(path: Path, ffmpeg: str, duration: float | None, frames_dir: Path, max_frames: int) -> list[str]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    if not duration or duration <= 0:
        out = frames_dir / "ref_frame_01.jpg"
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(path), "-frames:v", "1", str(out)],
                       capture_output=True, text=True, timeout=30)
        return [str(out)] if out.is_file() else []

    count = max(1, min(max_frames, int(duration) + 1 if duration < max_frames else max_frames))
    interval = duration / (count + 1)
    saved: list[str] = []
    for idx in range(1, count + 1):
        ts = round(idx * interval, 3)
        out = frames_dir / f"ref_frame_{idx:02d}.jpg"
        proc = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-ss", str(ts), "-i", str(path), "-frames:v", "1", str(out)],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0 and out.is_file():
            saved.append(str(out))
    return saved


def analyze_reference(ref_path: Path, frames_dir: Path | None, max_frames: int) -> dict:
    """Analyze a reference video or image and return a structured style profile."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Both ffmpeg and ffprobe must be installed on PATH.")

    basic = _probe_basic(ref_path, ffprobe)
    is_image = ref_path.suffix.lower() in IMAGE_EXTS
    profile: dict = {
        "reference_path": str(ref_path),
        "reference_kind": "image" if is_image else "video",
        "target_width": basic["width"] or 1920,
        "target_height": basic["height"] or 1080,
        "aspect_ratio": basic["aspect_ratio"] or "16:9",
        "target_fps": round(basic["fps"]) if basic["fps"] else 30,
        "duration_seconds": basic["duration_seconds"],
    }
    if is_image:
        v_proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(ref_path), "-vf", "signalstats,metadata=print", "-an", "-f", "null", "-"],
            capture_output=True, text=True, timeout=30,
        )
        v_log = v_proc.stderr + "\n" + v_proc.stdout
        y_vals = [float(v) for v in YAVG_RE.findall(v_log)]
        y_lows = [float(v) for v in YLOW_RE.findall(v_log)]
        y_highs = [float(v) for v in YHIGH_RE.findall(v_log)]
        sat_vals = [float(v) for v in SATAVG_RE.findall(v_log)]
        spread_vals = [h - l for h, l in zip(y_highs, y_lows) if h >= l]
        profile.update({
            "pacing": "medium",
            "avg_shot_duration_seconds": None,
            "recommended_transition": "fade",
            "recommended_transitions": ["smoothleft", "dissolve"],
            "recommended_motion": "gentle_push_in",
            "recommended_motion_sequence": ["push_in", "pan_right", "pull_out", "punch_in"],
            "recommended_effects": {
                "vignette": False,
                "sharpen": True,
                "progress_bar": basic["aspect_ratio"] in ("9:16", "1:1", "4:5"),
            },
            "visual_stats": {
                "avg_luma": round(statistics.mean(y_vals), 2) if y_vals else None,
                "luma_spread": round(statistics.mean(spread_vals), 2) if spread_vals else None,
                "avg_saturation": round(statistics.mean(sat_vals), 2) if sat_vals else None,
            },
            "sample_frames": [str(ref_path)],
        })
        return profile

    metrics = _analyze_video_metrics(ref_path, ffmpeg, basic["duration_seconds"], basic["has_audio"])
    profile.update(metrics)
    pacing = metrics["pacing"]
    motion_energy = metrics.get("avg_motion_energy") or 0.0
    is_vertical = basic["aspect_ratio"] in ("9:16", "1:1", "4:5")

    if pacing == "fast":
        transitions = (
            ["zoomin", "smoothleft", "fadewhite", "slideleft"]
            if motion_energy >= 4.0
            else ["smoothleft", "zoomin", "dissolve", "wipeleft"]
        )
        motion_seq = ["punch_in", "push_in", "pan_right", "pull_out", "pan_left"]
    elif pacing == "medium":
        transitions = ["smoothleft", "dissolve", "circleopen", "fade"]
        motion_seq = ["push_in", "pan_right", "punch_in", "pull_out"]
    else:
        transitions = ["dissolve", "fade", "fadeslow"]
        motion_seq = ["push_in", "pull_out", "pan_right", "none"]

    avg_luma = (metrics.get("visual_stats") or {}).get("avg_luma")
    profile["recommended_transition"] = transitions[0]
    profile["recommended_transitions"] = transitions
    profile["recommended_motion"] = (
        "punch_in_and_push" if pacing == "fast"
        else "gentle_push_in" if pacing == "medium"
        else "subtle_push"
    )
    profile["recommended_motion_sequence"] = motion_seq
    profile["recommended_effects"] = {
        "vignette": bool(avg_luma is not None and avg_luma < 115.0),
        "sharpen": True,
        "progress_bar": bool(is_vertical or pacing == "fast"),
    }
    profile["recommended_loudness_lufs"] = -14.0 if (
        metrics["audio_profile"].get("mean_volume_db") is not None
        and metrics["audio_profile"]["mean_volume_db"] > -18.0
    ) else -16.0

    if frames_dir:
        profile["sample_frames"] = _extract_sample_frames(
            ref_path, ffmpeg, basic["duration_seconds"], frames_dir, max_frames
        )
    return profile


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, help="Path to the reference video or image.")
    parser.add_argument("--frames-dir", default=None, help="Optional directory to save representative keyframes.")
    parser.add_argument("--max-frames", type=int, default=6, help="Maximum keyframes to extract for visual review.")
    parser.add_argument("--out", default=None, help="Optional path to write style_profile JSON.")
    args = parser.parse_args()

    ref_path = Path(args.reference).expanduser().resolve()
    if not ref_path.is_file():
        print(json.dumps({"ok": False, "error": f"Reference file not found: {ref_path}"}, indent=2))
        return 2

    frames_dir = Path(args.frames_dir).expanduser().resolve() if args.frames_dir else None
    try:
        profile = analyze_reference(ref_path, frames_dir, args.max_frames)
        profile["ok"] = True
        if args.out:
            out_path = Path(args.out).expanduser().resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
            profile["output_path"] = str(out_path)
        print(json.dumps(profile, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
