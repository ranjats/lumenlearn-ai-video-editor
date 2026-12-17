#!/usr/bin/env python3
"""Build an editable timeline.json from footage analysis and a reference style profile."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _safe_project_name(raw: str) -> str:
    cleaned = SAFE_NAME_RE.sub("-", raw.strip()).strip("-_")
    if not cleaned:
        raise ValueError("Project name must contain at least one alphanumeric character.")
    return cleaned


def _split_long_segment(start: float, end: float, max_len: float, pacing: str) -> list[dict]:
    """Split a long continuous segment into paced beats when reference pacing is fast/medium."""
    dur = end - start
    if dur <= max_len or max_len <= 0:
        return [{"start": round(start, 3), "end": round(end, 3), "zoom": False}]
    parts = []
    cur = start
    idx = 0
    while cur < end - 0.35:
        nxt = min(end, cur + max_len)
        if end - nxt < 0.8:
            nxt = end
        # Alternate subtle zoom punch-ins on fast-paced edits for visual variety
        zoom = (pacing == "fast" and idx % 2 == 1)
        parts.append({"start": round(cur, 3), "end": round(nxt, 3), "zoom": zoom})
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
) -> dict:
    """Create a structured, editable timeline dictionary guided by the reference profile."""
    pacing = (ref_profile or {}).get("pacing", "medium")
    target_w = int((ref_profile or {}).get("target_width") or 1920)
    target_h = int((ref_profile or {}).get("target_height") or 1080)
    target_fps = int((ref_profile or {}).get("target_fps") or 30)
    transition = (ref_profile or {}).get("recommended_transition", "cut")
    loudness_lufs = float((ref_profile or {}).get("recommended_loudness_lufs") or -16.0)
    aspect_ratio = (ref_profile or {}).get("aspect_ratio", "16:9")

    if fit_mode is None:
        fit_mode = "cover" if aspect_ratio in ("9:16", "1:1", "4:5") else "contain"

    # Determine segment pacing cap from reference shot duration
    avg_shot = (ref_profile or {}).get("avg_shot_duration_seconds")
    if pacing == "fast":
        max_beat = max(2.2, min(4.0, float(avg_shot or 2.8)))
    elif pacing == "medium":
        max_beat = max(4.5, min(8.0, float(avg_shot or 6.0)))
    else:
        max_beat = 0.0  # Keep full non-silent segments unbroken for slow pacing

    analysis_by_path = {
        str(Path(a["footage_path"]).resolve()): a
        for a in footage_analyses
        if a.get("footage_path")
    }

    clips: list[dict] = []
    for f_path in footage_paths:
        resolved = str(f_path.resolve())
        analysis = analysis_by_path.get(resolved)
        if analysis and analysis.get("keep_segments"):
            raw_segs = analysis["keep_segments"]
        else:
            dur = (analysis or {}).get("duration_seconds")
            if not dur:
                raise ValueError(f"Missing duration/keep_segments for footage: {f_path}")
            raw_segs = [{"start": 0.0, "end": float(dur)}]

        for seg in raw_segs:
            beats = _split_long_segment(float(seg["start"]), float(seg["end"]), max_beat, pacing)
            for b in beats:
                clips.append({
                    "id": f"clip_{len(clips) + 1:03d}",
                    "source": resolved,
                    "start": b["start"],
                    "end": b["end"],
                    "duration": round(b["end"] - b["start"], 3),
                    "zoom": b["zoom"],
                    "zoom_factor": 1.08 if b["zoom"] else 1.0,
                })

    output_video = workspace / "edited-videos" / project_name / "final.mp4"
    subtitles_dir = workspace / "subtitles" / project_name
    logs_dir = workspace / "logs" / project_name

    return {
        "schema_version": "1.0",
        "project_name": project_name,
        "workspace": str(workspace),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "reference_style": {
            "reference_path": (ref_profile or {}).get("reference_path"),
            "pacing": pacing,
            "avg_shot_duration_seconds": avg_shot,
            "aspect_ratio": aspect_ratio,
            "transition": transition,
        },
        "render_settings": {
            "target_width": target_w,
            "target_height": target_h,
            "target_fps": target_fps,
            "fit_mode": fit_mode,
            "transition": transition,
            "transition_duration": 0.35 if transition == "crossfade" else 0.0,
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
            sub_path, music_path, vo_path, args.fit_mode,
        )
        project_dir.mkdir(parents=True, exist_ok=True)
        timeline_path.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": True,
            "timeline_path": str(timeline_path),
            "clip_count": len(timeline["clips"]),
            "final_video": timeline["outputs"]["final_video"],
        }, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
