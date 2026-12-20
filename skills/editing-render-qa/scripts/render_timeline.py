#!/usr/bin/env python3
"""Render an editable LumenLearn timeline.json to MP4 using FFmpeg."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def _ffmpeg_has_filter(ffmpeg: str, filter_name: str) -> bool:
    proc = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15)
    return f" {filter_name} " in proc.stdout


def _probe_has_audio(ffprobe: str, path: Path) -> bool:
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=15,
    )
    if proc.returncode != 0:
        return False
    return bool(json.loads(proc.stdout or "{}").get("streams"))


def _escape_filter_path(path: Path) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _build_video_filter(idx: int, clip: dict, width: int, height: int, fps: int, fit_mode: str) -> str:
    start = float(clip["start"])
    end = float(clip["end"])
    dur = max(0.2, end - start)
    motion = clip.get("motion")
    if motion is None:
        motion = "punch_in" if clip.get("zoom") else "none"
    zoom_factor = float(clip.get("zoom_factor", 1.10))

    if fit_mode == "cover":
        scale_crop = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}"
        )
    else:
        scale_crop = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
        )

    parts = [
        f"trim=start={start}:end={end}",
        "setpts=PTS-STARTPTS",
        scale_crop,
    ]
    if motion == "punch_in" and zoom_factor > 1.0:
        parts.append(
            f"scale=trunc(iw*{zoom_factor}/2)*2:trunc(ih*{zoom_factor}/2)*2,"
            f"crop={width}:{height}"
        )
    elif motion == "push_in" and zoom_factor > 1.0:
        delta = round(zoom_factor - 1.0, 4)
        parts.append(
            f"scale=w='trunc({width}*(1+{delta}*min(1,t/{dur:.3f}))/2)*2':"
            f"h='trunc({height}*(1+{delta}*min(1,t/{dur:.3f}))/2)*2':eval=frame,"
            f"crop={width}:{height}"
        )
    parts.extend([f"fps={fps}", "setsar=1", "format=yuv420p"])
    return f"[{idx}:v]" + ",".join(parts) + f"[v{idx}]"


def _build_audio_filter(idx: int, clip: dict, has_audio: bool, gain: float) -> tuple[str, str]:
    start = float(clip["start"])
    end = float(clip["end"])
    dur = max(0.05, end - start)
    if has_audio:
        chain = (
            f"[{idx}:a]atrim=start={start}:end={end},"
            "asetpts=PTS-STARTPTS,"
            "aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo"
        )
        if gain != 1.0:
            chain += f",volume={gain}"
        return f"{chain}[a{idx}]", f"[a{idx}]"
    return (
        f"anullsrc=r=44100:cl=stereo:d={dur:.3f},"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]",
        f"[a{idx}]",
    )


def render_timeline(timeline_path: Path, overwrite: bool) -> dict:
    """Execute deterministic FFmpeg render from timeline.json and emit render-manifest.json."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Both ffmpeg and ffprobe must be installed on PATH.")

    tl = json.loads(timeline_path.read_text(encoding="utf-8"))
    clips = tl.get("clips", [])
    if not clips:
        raise ValueError("timeline.json has no clips to render.")

    out_video = Path(tl["outputs"]["final_video"]).expanduser().resolve()
    if out_video.exists() and not overwrite:
        raise FileExistsError(f"Output video already exists (pass --overwrite to replace): {out_video}")
    out_video.parent.mkdir(parents=True, exist_ok=True)

    rs = tl.get("render_settings", {})
    width = int(rs.get("target_width", 1920))
    height = int(rs.get("target_height", 1080))
    fps = int(rs.get("target_fps", 30))
    fit_mode = rs.get("fit_mode", "contain")
    transition = rs.get("transition", "cut")
    trans_dur = float(rs.get("transition_duration", 0.35))
    fade_in = float(rs.get("fade_in_seconds", 0.0))
    fade_out = float(rs.get("fade_out_seconds", 0.0))
    color_grade = rs.get("color_grade") or {}
    brightness = float(color_grade.get("brightness", 0.0))
    contrast = float(color_grade.get("contrast", 1.0))
    saturation = float(color_grade.get("saturation", 1.0))
    loudness = float(rs.get("loudness_lufs", -16.0))
    burn_subs_requested = bool(rs.get("burn_subtitles", True))

    audio_cfg = tl.get("audio_tracks", {})
    src_gain = float(audio_cfg.get("source_audio_gain", 1.0)) if audio_cfg.get("keep_source_audio", True) else 0.0
    vo_path = Path(audio_cfg["voiceover_path"]) if audio_cfg.get("voiceover_path") else None
    music_path = Path(audio_cfg["music_path"]) if audio_cfg.get("music_path") else None
    music_vol = float(audio_cfg.get("music_volume", 0.16))

    sub_cfg = tl.get("subtitles", {})
    srt_path = Path(sub_cfg["srt_path"]) if sub_cfg.get("srt_path") else None
    if srt_path and not srt_path.is_file():
        raise FileNotFoundError(f"Subtitles file not found: {srt_path}")

    cmd: list[str] = [ffmpeg, "-y" if overwrite else "-n", "-v", "error"]
    audio_cache: dict[Path, bool] = {}
    filter_parts: list[str] = []

    for idx, clip in enumerate(clips):
        src = Path(clip["source"]).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Clip source not found: {src}")
        if src not in audio_cache:
            audio_cache[src] = _probe_has_audio(ffprobe, src)
        cmd.extend(["-i", str(src)])
        filter_parts.append(_build_video_filter(idx, clip, width, height, fps, fit_mode))
        a_expr, _ = _build_audio_filter(idx, clip, audio_cache[src], src_gain)
        filter_parts.append(a_expr)

    next_input_idx = len(clips)
    vo_idx = None
    if vo_path:
        if not vo_path.is_file():
            raise FileNotFoundError(f"Voiceover file not found: {vo_path}")
        cmd.extend(["-i", str(vo_path)])
        vo_idx = next_input_idx
        next_input_idx += 1

    music_idx = None
    if music_path:
        if not music_path.is_file():
            raise FileNotFoundError(f"Music file not found: {music_path}")
        cmd.extend(["-stream_loop", "-1", "-i", str(music_path)])
        music_idx = next_input_idx
        next_input_idx += 1

    can_xfade = (
        transition == "crossfade"
        and len(clips) > 1
        and trans_dur > 0
        and all((float(c["end"]) - float(c["start"])) >= (trans_dur * 2.5) for c in clips)
    )

    if can_xfade:
        v_prev = "[v0]"
        a_prev = "[a0]"
        cum_dur = float(clips[0]["end"]) - float(clips[0]["start"])
        for i in range(1, len(clips)):
            offset = max(0.0, cum_dur - trans_dur)
            v_next = f"[vx{i}]"
            a_next = f"[ax{i}]"
            filter_parts.append(f"{v_prev}[v{i}]xfade=transition=fade:duration={trans_dur}:offset={offset:.3f}{v_next}")
            filter_parts.append(f"{a_prev}[a{i}]acrossfade=d={trans_dur}{a_next}")
            v_prev, a_prev = v_next, a_next
            cum_dur = offset + (float(clips[i]["end"]) - float(clips[i]["start"]))
        v_main, a_main = v_prev, a_prev
        total_dur = cum_dur
    else:
        concat_inputs = "".join(f"[v{i}][a{i}]" for i in range(len(clips)))
        filter_parts.append(f"{concat_inputs}concat=n={len(clips)}:v=1:a=1[vcat][acat]")
        v_main, a_main = "[vcat]", "[acat]"
        total_dur = sum(float(c["end"]) - float(c["start"]) for c in clips)

    # Apply reference-matched color grade + start/end fades on video
    v_post: list[str] = []
    color_applied = (brightness != 0.0 or contrast != 1.0 or saturation != 1.0)
    if color_applied:
        v_post.append(f"eq=brightness={brightness}:contrast={contrast}:saturation={saturation}")
    apply_fades = total_dur > (fade_in + fade_out + 0.3)
    if apply_fades and fade_in > 0:
        v_post.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if apply_fades and fade_out > 0:
        v_post.append(f"fade=t=out:st={max(0.0, total_dur - fade_out):.3f}:d={fade_out:.3f}")
    if v_post:
        filter_parts.append(f"{v_main}" + ",".join(v_post) + "[vpost]")
        v_main = "[vpost]"

    # Mix optional voiceover and background music + loudness + audio fade
    mix_labels = [a_main]
    if vo_idx is not None:
        filter_parts.append(
            f"[{vo_idx}:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
            "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[avo]"
        )
        mix_labels.append("[avo]")
    if music_idx is not None:
        filter_parts.append(
            f"[{music_idx}:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
            f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={music_vol}[amusic]"
        )
        mix_labels.append("[amusic]")

    a_post = f"loudnorm=I={loudness}:TP=-1.5:LRA=11"
    if apply_fades and fade_in > 0:
        a_post += f",afade=t=in:st=0:d={fade_in:.3f}"
    if apply_fades and fade_out > 0:
        a_post += f",afade=t=out:st={max(0.0, total_dur - fade_out):.3f}:d={fade_out:.3f}"

    if len(mix_labels) > 1:
        filter_parts.append(
            "".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2,{a_post}[aout]"
        )
    else:
        filter_parts.append(f"{a_main}{a_post}[aout]")

    # Subtitle handling: burn-in if libass subtitles filter is compiled, else soft-mux mov_text
    subtitle_mode = "none"
    srt_input_idx = None
    if srt_path:
        if burn_subs_requested and _ffmpeg_has_filter(ffmpeg, "subtitles"):
            escaped = _escape_filter_path(srt_path)
            filter_parts.append(f"{v_main}subtitles='{escaped}'[vout]")
            v_main = "[vout]"
            subtitle_mode = "burned_in"
        else:
            cmd.extend(["-i", str(srt_path)])
            srt_input_idx = next_input_idx
            subtitle_mode = "soft_muxed_mov_text"

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", v_main,
        "-map", "[aout]",
    ])
    if srt_input_idx is not None:
        cmd.extend(["-map", f"{srt_input_idx}:0", "-c:s", "mov_text"])

    cmd.extend([
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(out_video),
    ])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not out_video.is_file():
        raise RuntimeError(f"FFmpeg render failed: {proc.stderr.strip()}")

    motion_clips = sum(1 for c in clips if c.get("motion", "punch_in" if c.get("zoom") else "none") != "none")
    manifest = {
        "ok": True,
        "rendered_at_utc": datetime.now(timezone.utc).isoformat(),
        "timeline_path": str(timeline_path),
        "output_video": str(out_video),
        "edited_duration_seconds": round(total_dur, 3),
        "clip_count": len(clips),
        "motion_clips_count": motion_clips,
        "color_grade_applied": color_grade if color_applied else None,
        "fade_in_out_seconds": [fade_in, fade_out] if apply_fades else [0.0, 0.0],
        "transition_used": "crossfade" if can_xfade else "cut",
        "subtitle_mode": subtitle_mode,
        "srt_path": str(srt_path) if srt_path else None,
        "target_resolution": f"{width}x{height}",
        "target_fps": fps,
    }
    manifest_path = timeline_path.parent / "render-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeline", required=True, help="Path to project/<name>/timeline.json.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing rendered MP4 if present.")
    args = parser.parse_args()

    tl_path = Path(args.timeline).expanduser().resolve()
    if not tl_path.is_file():
        print(json.dumps({"ok": False, "error": f"Timeline file not found: {tl_path}"}, indent=2))
        return 2

    try:
        manifest = render_timeline(tl_path, args.overwrite)
        print(json.dumps(manifest, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
