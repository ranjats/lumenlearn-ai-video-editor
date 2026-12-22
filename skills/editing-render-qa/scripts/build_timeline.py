#!/usr/bin/env python3
"""Build an editable timeline.json from footage analysis, reference style, layouts, and assets."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path

SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")
DEFAULT_MOTIONS = ["push_in", "pan_right", "punch_in", "pull_out"]
DEFAULT_TRANSITIONS = ["smoothleft", "dissolve", "zoomin", "fade"]
LAYOUT_CHOICES = (
    "single",
    "split_vertical",
    "split_horizontal",
    "pip_bottom_right",
    "pip_bottom_left",
    "pip_top_right",
)


def _safe_project_name(raw: str) -> str:
    cleaned = SAFE_NAME_RE.sub("-", raw.strip()).strip("-_")
    if not cleaned:
        raise ValueError("Project name must contain at least one alphanumeric character.")
    return cleaned


def _probe_duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=15,
    )
    if proc.returncode != 0:
        return None
    try:
        val = json.loads(proc.stdout or "{}").get("format", {}).get("duration")
        return round(float(val), 3) if val not in (None, "N/A") else None
    except (TypeError, ValueError):
        return None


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
        return 1.24 if pacing == "fast" else 1.20
    if motion in ("push_in", "pull_out", "pan_left", "pan_right"):
        return 1.22 if pacing == "fast" else 1.18
    return 1.18


def _merge_short_segments(segments: list[dict], min_len: float = 1.4) -> list[dict]:
    """Merge micro-segments so xfade transitions and motion beats never get skipped."""
    if len(segments) <= 1:
        return segments
    merged: list[dict] = []
    for seg in segments:
        s = float(seg["start"])
        e = float(seg["end"])
        if merged and ((e - s) < min_len or (merged[-1]["end"] - merged[-1]["start"]) < min_len):
            if abs(s - merged[-1]["end"]) <= 0.8:
                merged[-1]["end"] = e
                continue
        if (e - s) >= 0.9 or not merged:
            merged.append({"start": s, "end": e})
    return merged


def _split_long_segment(
    start: float,
    end: float,
    max_len: float,
    pacing: str,
    motion_seq: list[str],
    beat_offset: int,
    force_split_min: float = 3.0,
) -> list[dict]:
    """Split a continuous segment into paced visual beats matching reference rhythm."""
    dur = end - start
    effective_max = max_len
    if dur >= force_split_min and dur <= max_len:
        effective_max = max(1.5, dur / 2.0)

    if dur <= effective_max or effective_max <= 0:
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
        nxt = min(end, cur + effective_max)
        if end - nxt < 1.3:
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


def _parse_sticker_spec(raw: str, edited_dur: float, idx: int, total_stickers: int) -> dict:
    """Parse `<path>` or `<path>@<start>-<end>` into an image_overlay entry."""
    if "@" in raw:
        path_part, win = raw.rsplit("@", 1)
        st_s, en_s = win.split("-", 1)
        st, en = float(st_s), float(en_s)
    else:
        path_part = raw
        slot = max(1.2, (edited_dur - 0.6) / max(1, total_stickers))
        st = round(0.4 + idx * slot, 3)
        en = round(min(edited_dur - 0.2, st + min(3.0, slot * 0.85)), 3)

    img_path = Path(path_part).expanduser().resolve()
    if not img_path.is_file():
        raise FileNotFoundError(f"Sticker/asset file not found: {img_path}")
    return {
        "type": "image_overlay",
        "path": str(img_path),
        "start": max(0.0, round(st, 3)),
        "end": max(0.2, round(en, 3)),
        "position": "top_right",
        "width_ratio": 0.22,
        "animation": "slide_up",
    }


def _parse_callout_spec(raw: str, edited_dur: float, idx: int, total: int, aspect_ratio: str) -> dict:
    """Parse `<headline>|<subtext>@<start>-<end>` (subtext and @window optional) into callout_card."""
    if "@" in raw:
        text_part, win = raw.rsplit("@", 1)
        st_s, en_s = win.split("-", 1)
        st, en = float(st_s), float(en_s)
    else:
        text_part = raw
        slot = max(1.5, (edited_dur - 0.6) / max(1, total))
        st = round(0.5 + idx * slot, 3)
        en = round(min(edited_dur - 0.2, st + min(3.4, slot * 0.85)), 3)

    if "|" in text_part:
        headline, subtext = [p.strip() for p in text_part.split("|", 1)]
    else:
        headline, subtext = text_part.strip(), ""

    return {
        "type": "callout_card",
        "headline": headline,
        "subtext": subtext,
        "text": f"{headline} — {subtext}" if subtext else headline,
        "start": max(0.0, round(st, 3)),
        "end": max(0.3, round(en, 3)),
        "position": "top" if aspect_ratio == "9:16" else "bottom_left",
        "animation": "slide_up",
    }


def build_timeline(
    workspace: Path,
    project_name: str,
    footage_paths: list[Path],
    broll_paths: list[Path],
    secondary_path: Path | None,
    layout_mode: str,
    ref_profile: dict | None,
    footage_analyses: list[dict],
    subtitles_path: Path | None,
    music_path: Path | None,
    voiceover_path: Path | None,
    logo_path: Path | None,
    logo_position: str,
    sticker_specs: list[str],
    callout_specs: list[str],
    sfx_paths: list[Path],
    fit_mode: str | None,
    title_text: str | None,
) -> dict:
    """Create a structured, editable timeline dictionary guided by the reference profile."""
    if layout_mode != "single" and not secondary_path:
        raise ValueError(f"Layout '{layout_mode}' requires --secondary <video-path>.")

    pacing = (ref_profile or {}).get("pacing", "medium")
    target_w = int((ref_profile or {}).get("target_width") or 1920)
    target_h = int((ref_profile or {}).get("target_height") or 1080)
    target_fps = int((ref_profile or {}).get("target_fps") or 30)
    loudness_lufs = float((ref_profile or {}).get("recommended_loudness_lufs") or -16.0)
    aspect_ratio = (ref_profile or {}).get("aspect_ratio", "16:9")

    if fit_mode is None:
        fit_mode = "cover" if aspect_ratio in ("9:16", "1:1", "4:5") else "contain"

    base_trans_dur = 0.35 if pacing == "fast" else (0.45 if pacing == "medium" else 0.50)
    avg_shot = (ref_profile or {}).get("avg_shot_duration_seconds")
    if pacing == "fast":
        max_beat = max(2.0, min(3.2, float(avg_shot or 2.4)))
    elif pacing == "medium":
        max_beat = max(3.0, min(5.0, float(avg_shot or 3.8)))
    else:
        max_beat = max(4.5, min(7.0, float(avg_shot or 5.5)))

    motion_seq = (ref_profile or {}).get("recommended_motion_sequence") or DEFAULT_MOTIONS
    transitions = (ref_profile or {}).get("recommended_transitions") or DEFAULT_TRANSITIONS
    rec_effects = (ref_profile or {}).get("recommended_effects") or {}

    analysis_by_path = {
        str(Path(a["footage_path"]).resolve()): a
        for a in footage_analyses
        if a.get("footage_path")
    }

    main_clips: list[dict] = []
    raw_total_dur = 0.0
    beat_idx = 0

    for f_path in footage_paths:
        resolved = str(f_path.resolve())
        analysis = analysis_by_path.get(resolved)
        dur_val = (analysis or {}).get("duration_seconds") or _probe_duration(f_path)
        if dur_val:
            raw_total_dur += float(dur_val)
        if analysis and analysis.get("keep_segments"):
            raw_segs = _merge_short_segments(analysis["keep_segments"], min_len=1.4)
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
                main_clips.append({
                    "role": "main",
                    "source": resolved,
                    "start": b["start"],
                    "end": b["end"],
                    "duration": round(b["end"] - b["start"], 3),
                    "speed": b["speed"],
                    "motion": b["motion"],
                    "zoom": b["zoom"],
                    "zoom_factor": b["zoom_factor"],
                })

    broll_clips: list[dict] = []
    for b_idx, bp in enumerate(broll_paths):
        b_dur = _probe_duration(bp)
        if not b_dur or b_dur <= 0:
            raise ValueError(f"Could not probe duration for B-roll clip: {bp}")
        use_dur = min(b_dur, max(2.0, max_beat))
        motion = motion_seq[(beat_idx + b_idx) % len(motion_seq)]
        broll_clips.append({
            "role": "broll",
            "source": str(bp.resolve()),
            "start": 0.0,
            "end": round(use_dur, 3),
            "duration": round(use_dur, 3),
            "speed": 1.0,
            "motion": motion,
            "zoom": motion != "none",
            "zoom_factor": _motion_params(motion, pacing),
        })

    clips: list[dict] = []
    if broll_clips:
        b_cursor = 0
        for idx, mc in enumerate(main_clips):
            clips.append(mc)
            if idx % 2 == 0 and b_cursor < len(broll_clips):
                clips.append(broll_clips[b_cursor])
                b_cursor += 1
        while b_cursor < len(broll_clips):
            clips.append(broll_clips[b_cursor])
            b_cursor += 1
    else:
        clips = main_clips

    for i, c in enumerate(clips):
        c["id"] = f"clip_{i + 1:03d}"
        c["transition_after"] = transitions[i % len(transitions)] if i < len(clips) - 1 else "none"

    min_clip_dur = min(c["duration"] for c in clips)
    trans_dur = round(min(base_trans_dur, max(0.15, min_clip_dur * 0.35)), 3)
    can_xfade = len(clips) > 1 and min_clip_dur >= 0.75 and trans_dur >= 0.15
    transition_mode = "xfade" if can_xfade else "cut"

    color_grade = _compute_color_grade(ref_profile, footage_analyses)
    overlap_total = trans_dur * (len(clips) - 1) if can_xfade else 0.0
    edited_dur = round(max(0.0, sum(c["duration"] for c in clips) - overlap_total), 3)
    trimmed_silence = round(max(0.0, raw_total_dur - sum(c["duration"] for c in main_clips)), 3) if raw_total_dur > 0 else 0.0

    sfx_events: list[dict] = []
    if sfx_paths and len(clips) > 1:
        cum = 0.0
        for i in range(len(clips) - 1):
            cum += clips[i]["duration"]
            boundary = max(0.0, cum - (trans_dur if can_xfade else 0.0))
            sfx_file = sfx_paths[i % len(sfx_paths)]
            sfx_events.append({
                "path": str(sfx_file.resolve()),
                "offset_seconds": round(boundary, 3),
                "volume": 0.45,
                "transition": clips[i]["transition_after"],
            })
            if can_xfade:
                cum -= trans_dur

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
    for idx, spec in enumerate(callout_specs):
        overlays.append(_parse_callout_spec(spec, edited_dur, idx, len(callout_specs), aspect_ratio))
    for idx, spec in enumerate(sticker_specs):
        overlays.append(_parse_sticker_spec(spec, edited_dur, idx, len(sticker_specs)))

    logo_cfg = None
    if logo_path:
        logo_cfg = {
            "path": str(logo_path.resolve()),
            "position": logo_position,
            "scale_width_ratio": 0.14,
            "opacity": 0.85,
        }

    layout_cfg = {
        "mode": layout_mode,
        "secondary_source": str(secondary_path.resolve()) if secondary_path else None,
        "pip_width_ratio": 0.32,
    }

    output_video = workspace / "edited-videos" / project_name / "final.mp4"
    subtitles_dir = workspace / "subtitles" / project_name
    logs_dir = workspace / "logs" / project_name

    return {
        "schema_version": "1.4",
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
            "broll_clip_count": len(broll_clips),
            "motion_clip_count": sum(1 for c in clips if c["motion"] != "none"),
            "transition_count": (len(clips) - 1) if can_xfade else 0,
            "sfx_count": len(sfx_events),
            "layout_mode": layout_mode,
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
        "layout": layout_cfg,
        "audio_tracks": {
            "keep_source_audio": True,
            "source_audio_gain": 0.35 if voiceover_path else 1.0,
            "voiceover_path": str(voiceover_path.resolve()) if voiceover_path else None,
            "music_path": str(music_path.resolve()) if music_path else None,
            "music_volume": 0.16,
            "sfx_events": sfx_events,
        },
        "logo": logo_cfg,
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
    parser.add_argument("--broll", action="append", default=[],
                        help="Optional B-roll cutaway video clip (repeatable).")
    parser.add_argument("--secondary", default=None,
                        help="Secondary video for split-screen or PiP layouts (speaker cam or screen recording).")
    parser.add_argument("--layout", choices=LAYOUT_CHOICES, default="single",
                        help="Video frame layout mode (default: single).")
    parser.add_argument("--footage-analysis", action="append", default=[],
                        help="Path to JSON output from analyze_footage.py (repeat matching --footage).")
    parser.add_argument("--reference-profile", default=None,
                        help="Path to JSON output from analyze_reference.py.")
    parser.add_argument("--subtitles", default=None, help="Optional path to .srt subtitles file.")
    parser.add_argument("--music", default=None, help="Optional path to background music audio file.")
    parser.add_argument("--voiceover", default=None, help="Optional path to voiceover audio file.")
    parser.add_argument("--logo", default=None, help="Optional logo/watermark image path from assets/.")
    parser.add_argument("--logo-position", choices=("top_right", "top_left", "bottom_right", "bottom_left"),
                        default="top_right", help="Corner position for logo watermark.")
    parser.add_argument("--sticker", action="append", default=[],
                        help="Optional PNG/image overlay from assets/ as <path> or <path>@<start>-<end>.")
    parser.add_argument("--callout", action="append", default=[],
                        help="Optional animated pop-up callout card as '<headline>|<subtext>@<start>-<end>'.")
    parser.add_argument("--sfx", action="append", default=[],
                        help="Optional transition sound effect audio file from sound/ (repeatable).")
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
        broll_paths = [Path(p).expanduser().resolve() for p in args.broll]
        sfx_paths = [Path(p).expanduser().resolve() for p in args.sfx]
        for fp in (*footage_paths, *broll_paths, *sfx_paths):
            if not fp.is_file():
                raise FileNotFoundError(f"Media file not found: {fp}")

        sec_path = Path(args.secondary).expanduser().resolve() if args.secondary else None
        if sec_path and not sec_path.is_file():
            raise FileNotFoundError(f"Secondary layout video not found: {sec_path}")

        logo_path = Path(args.logo).expanduser().resolve() if args.logo else None
        if logo_path and not logo_path.is_file():
            raise FileNotFoundError(f"Logo file not found: {logo_path}")

        ref_profile = _load_json(args.reference_profile)
        analyses = [_load_json(p) for p in args.footage_analysis if p]
        sub_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
        music_path = Path(args.music).expanduser().resolve() if args.music else None
        vo_path = Path(args.voiceover).expanduser().resolve() if args.voiceover else None

        timeline = build_timeline(
            workspace, project_name, footage_paths, broll_paths, sec_path, args.layout,
            ref_profile, [a for a in analyses if a is not None],
            sub_path, music_path, vo_path, logo_path, args.logo_position,
            args.sticker, args.callout, sfx_paths, args.fit_mode, args.title,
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
            "layout": timeline["layout"],
            "logo_configured": bool(timeline["logo"]),
            "overlays_configured": len(timeline["overlays"]),
            "final_video": timeline["outputs"]["final_video"],
        }, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
