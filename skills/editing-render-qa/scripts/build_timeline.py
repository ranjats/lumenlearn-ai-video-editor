#!/usr/bin/env python3
"""Build an editable timeline.json from footage analysis and a reference style profile."""
from __future__ import annotations

import argparse
import json
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path

SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")
DEFAULT_MOTIONS = ["push_in", "pan_right", "punch_in", "pull_out"]
DEFAULT_TRANSITIONS = ["smoothleft", "dissolve", "zoomin", "fade"]


def _safe_project_name(raw: str) -> str:
    cleaned = SAFE_NAME_RE.sub("-", raw.strip()).strip("-_")
    if not cleaned:
        raise ValueError("Project name must contain at least one alphanumeric character.")
    return cleaned


def _compute_color_grade(ref_profile: dict | None, footage_analyses: list[dict]) -> dict:
    """Compute bounded eq color/tone adjustments to align footage look with the reference."""
    neutral = {"brightness": 0.0, "contrast": 1.0, "saturation": 1.0}
    if not ref_profile:
        return neutral
    ref_vs = ref_profile.get("visual_stats") or {}
    raw_vs_list = [a.get("visual_stats") or {} for a in footage_analyses if a.get("visual_stats")]
    if not ref_vs or not raw_vs_list:
        return neutral

    def _mean_key(key: str) -> float | None:
        vals = [float(v[key]) for v in raw_vs_list if v.get(key) is not None]
        return statistics.mean(vals) if vals else None

    ref_luma = ref_vs.get("avg_luma")
    raw_luma = _mean_key("avg_luma")
    ref_spread = ref_vs.get("luma_spread")
    raw_spread = _mean_key("luma_spread")
    ref_sat = ref_vs.get("avg_saturation")
    raw_sat = _mean_key("avg_saturation")

    brightness = 0.0
    if ref_luma is not None and raw_luma is not None:
        brightness = max(-0.12, min(0.12, round(((float(ref_luma) - raw_luma) / 255.0) * 0.75, 3)))

    contrast = 1.0
    if ref_spread is not None and raw_spread is not None and raw_spread > 15.0:
        ratio = float(ref_spread) / raw_spread
        contrast = max(0.90, min(1.25, round(1.0 + 0.5 * (ratio - 1.0), 3)))

    saturation = 1.0
    if ref_sat is not None and raw_sat is not None and raw_sat > 8.0:
        ratio = float(ref_sat) / raw_sat
        saturation = max(0.80, min(1.35, round(1.0 + 0.6 * (ratio - 1.0), 3)))

    return {"brightness": brightness, "contrast": contrast, "saturation": saturation}


def _motion_params(motion: str, pacing: str) -> float:
    if motion == "none":
        return 1.0
    if motion == "punch_in":
        return 1.18 if pacing == "fast" else 1.14
    if motion in ("push_in", "pull_out", "pan_left", "pan_right"):
        return 1.16 if pacing == "fast" else 1.12
    return 1.12


def _split_long_segment(
    start: float,
    end: float,
    max_len: float,
    pacing: str,
    motion_seq: list[str],
    beat_offset: int,
) -> list[dict]:
    """Split a continuous segment into paced visual beats matching reference rhythm."""
    dur = end - start
    if dur <= max_len or max_len <= 0:
        motion = motion_seq[beat_offset % len(motion_seq)]
        return [{
            "start": round(start, 3),
            "end": round(end, 3),
            "motion": motion,
            "zoom": motion != "none",
            "zoom_factor": _motion_params(motion, pacing),
            "speed": 1.0,
        }]

    parts = []
    cur = start
    idx = beat_offset
    while cur < end - 0.35:
        nxt = min(end, cur + max_len)
        if end - nxt < 1.1:
            nxt = end
        motion = motion_seq[idx % len(motion_seq)]
        parts.append({
            "start": round(cur, 3),
            "end": round(nxt, 3),
            "motion": motion,
            "zoom": motion != "none",
            "zoom_factor": _motion_params(motion, pacing),
            "speed": 1.0,
        })
        cur = nxt
        idx += 1
    return parts


def build_timeline(
    workspace: Path,
    project_name: str,
    footage_paths: list[Path],
    ref_profile: dict | None,
    footage_analyses: list[dict],
    subtitles_path: Path | None,
    music_path: Path | None,
    voiceover_path: Path | None,
    fit_mode: str | None,
    title_text: str | None,
) -> dict:
    """Create a structured, editable timeline dictionary guided by the reference profile."""
    pacing = (ref_profile or {}).get("pacing", "medium")
    target_w = int((ref_profile or {}).get("target_width") or 1920)
    target_h = int((ref_profile or {}).get("target_height") or 1080)
    target_fps = int((ref_profile or {}).get("target_fps") or 30)
    loudness_lufs = float((ref_profile or {}).get("recommended_loudness_lufs") or -16.0)
    aspect_ratio = (ref_profile or {}).get("aspect_ratio", "16:9")

    if fit_mode is None:
        fit_mode = "cover" if aspect_ratio in ("9:16", "1:1", "4:5") else "contain"

    trans_dur = 0.35 if pacing == "fast" else (0.45 if pacing == "medium" else 0.55)
    avg_shot = (ref_profile or {}).get("avg_shot_duration_seconds")
    if pacing == "fast":
        max_beat = max(2.2, min(3.5, float(avg_shot or 2.6)))
    elif pacing == "medium":
        max_beat = max(3.5, min(6.0, float(avg_shot or 4.5)))
    else:
        max_beat = max(6.5, min(10.0, float(avg_shot or 8.0)))

    motion_seq = (ref_profile or {}).get("recommended_motion_sequence") or DEFAULT_MOTIONS
    transitions = (ref_profile or {}).get("recommended_transitions") or DEFAULT_TRANSITIONS
    rec_effects = (ref_profile or {}).get("recommended_effects") or {}

    analysis_by_path = {
        str(Path(a["footage_path"]).resolve()): a
        for a in footage_analyses
        if a.get("footage_path")
    }

    clips: list[dict] = []
    raw_total_dur = 0.0
    beat_idx = 0

    for f_path in footage_paths:
        resolved = str(f_path.resolve())
        analysis = analysis_by_path.get(resolved)
        dur_val = (analysis or {}).get("duration_seconds")
        if dur_val:
            raw_total_dur += float(dur_val)
        if analysis and analysis.get("keep_segments"):
            raw_segs = analysis["keep_segments"]
        elif dur_val:
            raw_segs = [{"start": 0.0, "end": float(dur_val)}]
        else:
            raise ValueError(f"Missing duration/keep_segments for footage: {f_path}")

        for seg in raw_segs:
            beats = _split_long_segment(
                float(seg["start"]), float(seg["end"]), max_beat, pacing, motion_seq, beat_idx
            )
            beat_idx += len(beats)
            for b in beats:
                clips.append({
                    "id": f"clip_{len(clips) + 1:03d}",
                    "source": resolved,
                    "start": b["start"],
                    "end": b["end"],
                    "duration": round(b["end"] - b["start"], 3),
                    "speed": b["speed"],
                    "motion": b["motion"],
                    "zoom": b["zoom"],
                    "zoom_factor": b["zoom_factor"],
                    "transition_after": "none",
                })

    for i in range(len(clips) - 1):
        clips[i]["transition_after"] = transitions[i % len(transitions)]

    can_xfade = (
        len(clips) > 1
        and all(c["duration"] >= trans_dur * 2.5 for c in clips)
    )
    transition_mode = "xfade" if can_xfade else "cut"

    color_grade = _compute_color_grade(ref_profile, footage_analyses)
    overlap_total = trans_dur * (len(clips) - 1) if can_xfade else 0.0
    edited_dur = round(max(0.0, sum(c["duration"] for c in clips) - overlap_total), 3)
    trimmed_silence = round(max(0.0, raw_total_dur - sum(c["duration"] for c in clips)), 3) if raw_total_dur > 0 else 0.0

    overlays: list[dict] = []
    if title_text:
        overlays.append({
            "type": "lower_third",
            "text": title_text,
            "start": 0.4,
            "end": min(4.0, max(1.8, edited_dur - 0.5)),
            "position": "bottom" if aspect_ratio != "9:16" else "top",
            "animation": "slide_up",
        })

    output_video = workspace / "edited-videos" / project_name / "final.mp4"
    subtitles_dir = workspace / "subtitles" / project_name
    logs_dir = workspace / "logs" / project_name

    return {
        "schema_version": "1.2",
        "project_name": project_name,
        "workspace": str(workspace),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "reference_style": {
            "reference_path": (ref_profile or {}).get("reference_path"),
            "pacing": pacing,
            "avg_shot_duration_seconds": avg_shot,
            "aspect_ratio": aspect_ratio,
            "recommended_motion_sequence": motion_seq,
            "recommended_transitions": transitions,
        },
        "summary_vs_raw": {
            "raw_total_duration_seconds": round(raw_total_dur, 3),
            "edited_duration_seconds": edited_dur,
            "trimmed_silence_seconds": trimmed_silence,
            "clip_count": len(clips),
            "motion_clip_count": sum(1 for c in clips if c["motion"] != "none"),
            "transition_count": (len(clips) - 1) if can_xfade else 0,
        },
        "render_settings": {
            "target_width": target_w,
            "target_height": target_h,
            "target_fps": target_fps,
            "fit_mode": fit_mode,
            "transition": transition_mode,
            "transition_duration": trans_dur if can_xfade else 0.0,
            "fade_in_seconds": 0.35,
            "fade_out_seconds": 0.45,
            "color_grade": color_grade,
            "effects": {
                "vignette": bool(rec_effects.get("vignette", False)),
                "sharpen": bool(rec_effects.get("sharpen", True)),
                "progress_bar": bool(rec_effects.get("progress_bar", aspect_ratio in ("9:16", "1:1", "4:5") or pacing == "fast")),
            },
            "loudness_lufs": loudness_lufs,
            "burn_subtitles": True,
        },
        "audio_tracks": {
            "keep_source_audio": True,
            "source_audio_gain": 0.35 if voiceover_path else 1.0,
            "voiceover_path": str(voiceover_path.resolve()) if voiceover_path else None,
            "music_path": str(music_path.resolve()) if music_path else None,
            "music_volume": 0.16,
        },
        "subtitles": {
            "srt_path": str(subtitles_path.resolve()) if subtitles_path else None,
            "subtitles_dir": str(subtitles_dir),
        },
        "overlays": overlays,
        "outputs": {
            "final_video": str(output_video),
            "logs_dir": str(logs_dir),
        },
        "clips": clips,
    }


def _load_json(path_str: str | None) -> dict | None:
    if not path_str:
        return None
    p = Path(path_str).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"JSON file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Path to the user-selected video workspace.")
    parser.add_argument("--project", required=True, help="Safe project name for isolated output folders.")
    parser.add_argument("--footage", required=True, action="append",
                        help="Path to raw footage file (repeat for multi-clip combine).")
    parser.add_argument("--footage-analysis", action="append", default=[],
                        help="Path to JSON output from analyze_footage.py (repeat matching --footage).")
    parser.add_argument("--reference-profile", default=None,
                        help="Path to JSON output from analyze_reference.py.")
    parser.add_argument("--subtitles", default=None, help="Optional path to .srt subtitles file.")
    parser.add_argument("--music", default=None, help="Optional path to background music audio file.")
    parser.add_argument("--voiceover", default=None, help="Optional path to voiceover audio file.")
    parser.add_argument("--title", default=None, help="Optional animated title/lower-third overlay text.")
    parser.add_argument("--fit-mode", choices=("cover", "contain"), default=None,
                        help="Override aspect-ratio fit mode (default inferred from reference).")
    parser.add_argument("--overwrite", action="store_true",
                        help="Allow overwriting an existing project timeline.json.")
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    if not workspace.is_dir():
        print(json.dumps({"ok": False, "error": f"Workspace not found: {workspace}"}, indent=2))
        return 2

    try:
        project_name = _safe_project_name(args.project)
        project_dir = workspace / "project" / project_name
        timeline_path = project_dir / "timeline.json"
        if timeline_path.exists() and not args.overwrite:
            print(json.dumps({
                "ok": False,
                "error": f"Timeline already exists (use a new project name or --overwrite): {timeline_path}",
            }, indent=2))
            return 2

        footage_paths = [Path(p).expanduser().resolve() for p in args.footage]
        for fp in footage_paths:
            if not fp.is_file():
                raise FileNotFoundError(f"Footage file not found: {fp}")

        ref_profile = _load_json(args.reference_profile)
        analyses = [_load_json(p) for p in args.footage_analysis if p]
        sub_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
        music_path = Path(args.music).expanduser().resolve() if args.music else None
        vo_path = Path(args.voiceover).expanduser().resolve() if args.voiceover else None

        timeline = build_timeline(
            workspace, project_name, footage_paths, ref_profile,
            [a for a in analyses if a is not None],
            sub_path, music_path, vo_path, args.fit_mode, args.title,
        )
        project_dir.mkdir(parents=True, exist_ok=True)
        timeline_path.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": True,
            "timeline_path": str(timeline_path),
            "clip_count": len(timeline["clips"]),
            "summary_vs_raw": timeline["summary_vs_raw"],
            "color_grade": timeline["render_settings"]["color_grade"],
            "effects": timeline["render_settings"]["effects"],
            "final_video": timeline["outputs"]["final_video"],
        }, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
