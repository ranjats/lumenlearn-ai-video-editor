#!/usr/bin/env python3
"""Render an editable LumenLearn timeline.json with transitions, motion, layouts, effects, and overlays."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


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


def _clip_effective_duration(clip: dict) -> float:
    speed = max(0.5, min(2.0, float(clip.get("speed", 1.0))))
    return max(0.1, (float(clip["end"]) - float(clip["start"])) / speed)


def _build_video_filter(idx: int, clip: dict, width: int, height: int, fps: int, fit_mode: str) -> str:
    start = float(clip["start"])
    end = float(clip["end"])
    speed = max(0.5, min(2.0, float(clip.get("speed", 1.0))))
    dur = _clip_effective_duration(clip)
    motion = clip.get("motion")
    if motion is None:
        motion = "punch_in" if clip.get("zoom") else "none"
    zoom_factor = float(clip.get("zoom_factor", 1.18))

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

    pts_expr = "PTS-STARTPTS" if speed == 1.0 else f"(PTS-STARTPTS)/{speed:.4f}"
    parts = [f"trim=start={start}:end={end}", f"setpts={pts_expr}", scale_crop]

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
    elif motion == "pull_out" and zoom_factor > 1.0:
        delta = round(zoom_factor - 1.0, 4)
        parts.append(
            f"scale=w='trunc({width}*({zoom_factor:.4f}-{delta}*min(1,t/{dur:.3f}))/2)*2':"
            f"h='trunc({height}*({zoom_factor:.4f}-{delta}*min(1,t/{dur:.3f}))/2)*2':eval=frame,"
            f"crop={width}:{height}"
        )
    elif motion == "pan_right" and zoom_factor > 1.0:
        sw = int(width * zoom_factor) // 2 * 2
        sh = int(height * zoom_factor) // 2 * 2
        parts.append(f"scale={sw}:{sh},crop={width}:{height}:'(iw-{width})*min(1,t/{dur:.3f})':(ih-{height})/2")
    elif motion == "pan_left" and zoom_factor > 1.0:
        sw = int(width * zoom_factor) // 2 * 2
        sh = int(height * zoom_factor) // 2 * 2
        parts.append(f"scale={sw}:{sh},crop={width}:{height}:'(iw-{width})*(1-min(1,t/{dur:.3f}))':(ih-{height})/2")

    parts.extend([f"fps={fps}", "setsar=1", "format=yuv420p"])
    return f"[{idx}:v]" + ",".join(parts) + f"[v{idx}]"


def _build_audio_filter(idx: int, clip: dict, has_audio: bool, gain: float) -> tuple[str, str]:
    start = float(clip["start"])
    end = float(clip["end"])
    speed = max(0.5, min(2.0, float(clip.get("speed", 1.0))))
    dur = _clip_effective_duration(clip)
    if has_audio:
        chain = (
            f"[{idx}:a]atrim=start={start}:end={end},"
            "asetpts=PTS-STARTPTS,"
            "aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo"
        )
        if speed != 1.0:
            chain += f",atempo={speed:.4f}"
        if gain != 1.0:
            chain += f",volume={gain}"
        return f"{chain}[a{idx}]", f"[a{idx}]"
    return (
        f"anullsrc=r=44100:cl=stereo:d={dur:.3f},"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]",
        f"[a{idx}]",
    )


def _srt_to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _parse_srt_overlays(srt_path: Path, total_dur: float) -> list[dict]:
    overlays = []
    blocks = re.split(r"\r?\n\s*\r?\n", srt_path.read_text(encoding="utf-8").strip())
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        m = None
        text_start = 1
        for i, ln in enumerate(lines[:2]):
            m = SRT_TIME_RE.search(ln)
            if m:
                text_start = i + 1
                break
        if not m or text_start >= len(lines):
            continue
        st = _srt_to_seconds(*m.groups()[:4])
        en = min(total_dur, _srt_to_seconds(*m.groups()[4:]))
        txt = " ".join(lines[text_start:])
        if txt and en > st >= 0 and st < total_dur:
            overlays.append({
                "type": "caption",
                "text": txt,
                "start": round(st, 3),
                "end": round(en, 3),
                "position": "bottom",
                "animation": "pop",
            })
    return overlays


def _load_pil_font(size: int):
    from PIL import ImageFont  # type: ignore

    for candidate in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text(draw, text: str, font, max_w: int) -> str:
    words = text.split()
    if not words:
        return ""
    lines = [words[0]]
    for w in words[1:]:
        test = f"{lines[-1]} {w}"
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            lines[-1] = test
        else:
            lines.append(w)
    return "\n".join(lines)


def _render_text_overlay_png(ov: dict, width: int, height: int, out_png: Path) -> None:
    from PIL import Image, ImageDraw  # type: ignore

    ov_type = ov.get("type", "lower_third")
    if ov_type == "callout_card":
        headline = str(ov.get("headline") or ov.get("text", "")).strip()
        subtext = str(ov.get("subtext", "")).strip()
        h_size = max(22, int(height * 0.044))
        s_size = max(16, int(height * 0.028))
        h_font = _load_pil_font(h_size)
        s_font = _load_pil_font(s_size)

        dummy = Image.new("RGBA", (10, 10))
        d0 = ImageDraw.Draw(dummy)
        max_w = int(width * 0.72)
        h_wrap = _wrap_text(d0, headline, h_font, max_w)
        h_box = d0.multiline_textbbox((0, 0), h_wrap, font=h_font, spacing=5)
        hw, hh = h_box[2] - h_box[0], h_box[3] - h_box[1]

        sw, sh, s_wrap, s_box = 0, 0, "", (0, 0, 0, 0)
        if subtext:
            s_wrap = _wrap_text(d0, subtext, s_font, max_w)
            s_box = d0.multiline_textbbox((0, 0), s_wrap, font=s_font, spacing=4)
            sw, sh = s_box[2] - s_box[0], s_box[3] - s_box[1]

        pad_x = max(24, int(h_size * 0.8))
        pad_y = max(16, int(h_size * 0.55))
        accent_w = 10
        gap = 8 if subtext else 0
        box_w = min(width - 24, max(hw, sw) + pad_x * 2 + accent_w)
        box_h = hh + sh + gap + pad_y * 2

        img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle([(0, 0), (box_w - 1, box_h - 1)], radius=18,
                               fill=(16, 20, 32, 232), outline=(255, 90, 54, 210), width=2)
        draw.rounded_rectangle([(0, 0), (accent_w + 4, box_h - 1)], radius=8, fill=(255, 90, 54, 255))
        draw.multiline_text((pad_x + accent_w - h_box[0], pad_y - h_box[1]),
                            h_wrap, font=h_font, fill=(255, 255, 255, 255), spacing=5)
        if subtext:
            draw.multiline_text((pad_x + accent_w - s_box[0], pad_y + hh + gap - s_box[1]),
                                s_wrap, font=s_font, fill=(210, 222, 240, 255), spacing=4)
        img.save(out_png, format="PNG")
        return

    font_size = max(20, int(height * (0.042 if ov_type == "caption" else 0.045)))
    font = _load_pil_font(font_size)

    dummy = Image.new("RGBA", (10, 10))
    d0 = ImageDraw.Draw(dummy)
    wrapped = _wrap_text(d0, str(ov.get("text", "")), font, int(width * 0.80))
    bbox = d0.multiline_textbbox((0, 0), wrapped, font=font, spacing=6)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    pad_x = max(20, int(font_size * 0.7))
    pad_y = max(12, int(font_size * 0.45))
    accent_w = 8 if ov_type in ("lower_third", "title") else 0
    box_w = min(width - 20, tw + pad_x * 2 + accent_w)
    box_h = th + pad_y * 2

    img = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg = (16, 20, 30, 215) if ov_type != "caption" else (12, 14, 20, 220)
    draw.rounded_rectangle([(0, 0), (box_w - 1, box_h - 1)], radius=14, fill=bg)
    if accent_w:
        draw.rounded_rectangle([(0, 0), (accent_w + 4, box_h - 1)], radius=6, fill=(255, 90, 54, 255))

    draw.multiline_text(
        (pad_x + accent_w - bbox[0], pad_y - bbox[1]),
        wrapped,
        font=font,
        fill=(255, 255, 255, 255),
        align="center" if ov_type == "caption" else "left",
        spacing=6,
    )
    img.save(out_png, format="PNG")


def _overlay_xy_expr(position: str, animation: str, start: float) -> tuple[str, str]:
    if position == "top":
        x_expr, y_base = "(W-w)/2", "H*0.08"
    elif position == "center":
        x_expr, y_base = "(W-w)/2", "(H-h)/2"
    elif position == "top_right":
        x_expr, y_base = "W-w-W*0.04", "H*0.06"
    elif position == "top_left":
        x_expr, y_base = "W*0.04", "H*0.06"
    elif position == "bottom_right":
        x_expr, y_base = "W-w-W*0.04", "H-h-H*0.08"
    elif position == "bottom_left":
        x_expr, y_base = "W*0.04", "H-h-H*0.08"
    else:
        x_expr, y_base = "(W-w)/2", "H-h-H*0.09"

    if animation == "slide_up":
        return x_expr, f"'{y_base}+max(0,1-(t-{start:.3f})/0.30)*40'"
    return x_expr, f"'{y_base}'"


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
    transition_mode = rs.get("transition", "cut")
    trans_dur = float(rs.get("transition_duration", 0.35))
    fade_in = float(rs.get("fade_in_seconds", 0.0))
    fade_out = float(rs.get("fade_out_seconds", 0.0))
    color_grade = rs.get("color_grade") or {}
    brightness = float(color_grade.get("brightness", 0.0))
    contrast = float(color_grade.get("contrast", 1.0))
    saturation = float(color_grade.get("saturation", 1.0))
    effects_cfg = rs.get("effects") or {}
    use_vignette = bool(effects_cfg.get("vignette", False))
    use_sharpen = bool(effects_cfg.get("sharpen", False))
    use_progress_bar = bool(effects_cfg.get("progress_bar", False))
    loudness = float(rs.get("loudness_lufs", -16.0))
    burn_subs_requested = bool(rs.get("burn_subtitles", True))

    layout_cfg = tl.get("layout") or {}
    layout_mode = layout_cfg.get("mode", "single")
    sec_source = Path(layout_cfg["secondary_source"]).expanduser().resolve() if layout_cfg.get("secondary_source") else None
    pip_ratio = float(layout_cfg.get("pip_width_ratio", 0.32))
    if layout_mode != "single" and (not sec_source or not sec_source.is_file()):
        raise FileNotFoundError(f"Layout '{layout_mode}' requires existing secondary_source: {sec_source}")

    audio_cfg = tl.get("audio_tracks", {})
    src_gain = float(audio_cfg.get("source_audio_gain", 1.0)) if audio_cfg.get("keep_source_audio", True) else 0.0
    vo_path = Path(audio_cfg["voiceover_path"]) if audio_cfg.get("voiceover_path") else None
    music_path = Path(audio_cfg["music_path"]) if audio_cfg.get("music_path") else None
    music_vol = float(audio_cfg.get("music_volume", 0.16))
    sfx_events = list(audio_cfg.get("sfx_events") or [])
    logo_cfg = tl.get("logo")

    sub_cfg = tl.get("subtitles", {})
    srt_path = Path(sub_cfg["srt_path"]) if sub_cfg.get("srt_path") else None
    if srt_path and not srt_path.is_file():
        raise FileNotFoundError(f"Subtitles file not found: {srt_path}")

    has_pillow = False
    try:
        import PIL  # noqa: F401
        has_pillow = True
    except ImportError:
        has_pillow = False

    with tempfile.TemporaryDirectory(prefix="lumenlearn_render_") as tmp_dir:
        tmp_path = Path(tmp_dir)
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
            transition_mode in ("xfade", "crossfade")
            and len(clips) > 1
            and trans_dur > 0
            and all(_clip_effective_duration(c) >= (trans_dur * 2.2) for c in clips)
        )

        transitions_applied: list[str] = []
        if can_xfade:
            v_prev = "[v0]"
            a_prev = "[a0]"
            cum_dur = _clip_effective_duration(clips[0])
            for i in range(1, len(clips)):
                t_name = clips[i - 1].get("transition_after", "smoothleft")
                if t_name == "none":
                    t_name = "fade"
                transitions_applied.append(t_name)
                offset = max(0.0, cum_dur - trans_dur)
                v_next = f"[vx{i}]"
                a_next = f"[ax{i}]"
                filter_parts.append(
                    f"{v_prev}[v{i}]xfade=transition={t_name}:duration={trans_dur}:offset={offset:.3f}{v_next}"
                )
                filter_parts.append(f"{a_prev}[a{i}]acrossfade=d={trans_dur}{a_next}")
                v_prev, a_prev = v_next, a_next
                cum_dur = offset + _clip_effective_duration(clips[i])
            v_main, a_main = v_prev, a_prev
            total_dur = cum_dur
        else:
            concat_inputs = "".join(f"[v{i}][a{i}]" for i in range(len(clips)))
            filter_parts.append(f"{concat_inputs}concat=n={len(clips)}:v=1:a=1[vcat][acat]")
            v_main, a_main = "[vcat]", "[acat]"
            total_dur = sum(_clip_effective_duration(c) for c in clips)

        # Apply split-screen or Picture-in-Picture layout when configured
        if layout_mode != "single" and sec_source is not None:
            cmd.extend(["-stream_loop", "-1", "-t", f"{total_dur:.3f}", "-i", str(sec_source)])
            sec_in = next_input_idx
            next_input_idx += 1

            if layout_mode == "split_vertical":
                h_top = (height // 2) // 2 * 2
                h_bot = (height - h_top) // 2 * 2
                filter_parts.append(
                    f"{v_main}scale={width}:{h_top}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{h_top},setsar=1,format=yuv420p[vtop]"
                )
                filter_parts.append(
                    f"[{sec_in}:v]trim=0:{total_dur:.3f},setpts=PTS-STARTPTS,"
                    f"scale={width}:{h_bot}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{h_bot},fps={fps},setsar=1,format=yuv420p[vbot]"
                )
                filter_parts.append("[vtop][vbot]vstack=inputs=2,format=yuv420p[vlayout]")
                v_main = "[vlayout]"
            elif layout_mode == "split_horizontal":
                w_left = (width // 2) // 2 * 2
                w_right = (width - w_left) // 2 * 2
                filter_parts.append(
                    f"{v_main}scale={w_left}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={w_left}:{height},setsar=1,format=yuv420p[vleft]"
                )
                filter_parts.append(
                    f"[{sec_in}:v]trim=0:{total_dur:.3f},setpts=PTS-STARTPTS,"
                    f"scale={w_right}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={w_right}:{height},fps={fps},setsar=1,format=yuv420p[vright]"
                )
                filter_parts.append("[vleft][vright]hstack=inputs=2,format=yuv420p[vlayout]")
                v_main = "[vlayout]"
            else:
                pip_w = max(120, int(width * pip_ratio) // 2 * 2)
                pip_h = max(90, int(pip_w * 9 / 16) // 2 * 2)
                pos_key = layout_mode.replace("pip_", "")
                px, py = _overlay_xy_expr(pos_key, "none", 0.0)
                filter_parts.append(
                    f"[{sec_in}:v]trim=0:{total_dur:.3f},setpts=PTS-STARTPTS,"
                    f"scale={pip_w}:{pip_h}:force_original_aspect_ratio=increase,"
                    f"crop={pip_w}:{pip_h},pad=iw+8:ih+8:4:4:0xFF5A36,fps={fps},setsar=1,format=yuv420p[vpip]"
                )
                filter_parts.append(
                    f"{v_main}[vpip]overlay=x='{px}':y={py}:shortest=1,format=yuv420p[vlayout]"
                )
                v_main = "[vlayout]"

        # Post-processing: color grade, sharpen, vignette, fades
        v_post: list[str] = []
        color_applied = (brightness != 0.0 or contrast != 1.0 or saturation != 1.0)
        if color_applied:
            v_post.append(f"eq=brightness={brightness}:contrast={contrast}:saturation={saturation}")
        if use_sharpen:
            v_post.append("unsharp=5:5:0.7:5:5:0.0")
        if use_vignette:
            v_post.append("vignette=PI/5")
        apply_fades = total_dur > (fade_in + fade_out + 0.3)
        if apply_fades and fade_in > 0:
            v_post.append(f"fade=t=in:st=0:d={fade_in:.3f}")
        if apply_fades and fade_out > 0:
            v_post.append(f"fade=t=out:st={max(0.0, total_dur - fade_out):.3f}:d={fade_out:.3f}")
        if v_post:
            filter_parts.append(f"{v_main}" + ",".join(v_post) + "[vpost]")
            v_main = "[vpost]"

        # Animated progress bar overlay
        if use_progress_bar and total_dur > 0.2:
            bar_h = max(4, int(height * 0.006))
            cmd.extend(["-f", "lavfi", "-i", f"color=c=0xFF5A36@0.9:s={width}x{bar_h}:r={fps}:d={total_dur:.3f}"])
            bar_idx = next_input_idx
            next_input_idx += 1
            filter_parts.append(
                f"{v_main}[{bar_idx}:v]overlay=x='-W+(W*t/{total_dur:.3f})':y=H-{bar_h}:shortest=1,format=yuv420p[vbar]"
            )
            v_main = "[vbar]"

        # Logo watermark overlay (from assets/, no Pillow required)
        logo_applied = False
        if logo_cfg and logo_cfg.get("path"):
            l_path = Path(logo_cfg["path"]).expanduser().resolve()
            if not l_path.is_file():
                raise FileNotFoundError(f"Logo file not found: {l_path}")
            cmd.extend(["-loop", "1", "-t", f"{total_dur + 0.2:.3f}", "-i", str(l_path)])
            logo_in = next_input_idx
            next_input_idx += 1
            lw = max(32, int(width * float(logo_cfg.get("scale_width_ratio", 0.14))) // 2 * 2)
            opacity = max(0.1, min(1.0, float(logo_cfg.get("opacity", 0.85))))
            lx, ly = _overlay_xy_expr(logo_cfg.get("position", "top_right"), "none", 0.0)
            filter_parts.append(f"[{logo_in}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa={opacity:.2f}[vlogo]")
            filter_parts.append(f"{v_main}[vlogo]overlay=x='{lx}':y={ly}:shortest=1,format=yuv420p[vwithlogo]")
            v_main = "[vwithlogo]"
            logo_applied = True

        # Subtitles + animated overlays (text/callout cards use Pillow; image_overlay works with pure FFmpeg)
        libass_available = _ffmpeg_has_filter(ffmpeg, "subtitles")
        overlays = list(tl.get("overlays") or [])
        subtitle_mode = "none"
        srt_input_idx = None

        if srt_path:
            if burn_subs_requested and libass_available:
                escaped = _escape_filter_path(srt_path)
                filter_parts.append(f"{v_main}subtitles='{escaped}'[vsub]")
                v_main = "[vsub]"
                subtitle_mode = "burned_in_libass"
            else:
                if burn_subs_requested and has_pillow:
                    overlays.extend(_parse_srt_overlays(srt_path, total_dur))
                    subtitle_mode = "burned_in_pillow_and_mov_text"
                else:
                    subtitle_mode = "soft_muxed_mov_text"
                cmd.extend(["-i", str(srt_path)])
                srt_input_idx = next_input_idx
                next_input_idx += 1

        text_overlays_rendered = 0
        callout_cards_rendered = 0
        image_overlays_rendered = 0
        overlays_skipped_missing_pillow = 0

        for ov_i, ov in enumerate(overlays):
            st = float(ov.get("start", 0.0))
            en = min(total_dur, float(ov.get("end", total_dur)))
            if en <= st or st >= total_dur:
                continue

            ov_type = ov.get("type", "lower_third")
            if ov_type == "image_overlay":
                img_path = Path(ov["path"]).expanduser().resolve()
                if not img_path.is_file():
                    raise FileNotFoundError(f"Overlay asset not found: {img_path}")
                cmd.extend(["-loop", "1", "-t", f"{en + 0.2:.3f}", "-i", str(img_path)])
                ov_in = next_input_idx
                next_input_idx += 1
                target_iw = max(48, int(width * float(ov.get("width_ratio", 0.22))) // 2 * 2)
                fade_d = min(0.20, max(0.05, (en - st) / 3.0))
                ov_lbl = f"[ovf{ov_i}]"
                out_lbl = f"[vov{ov_i}]"
                filter_parts.append(
                    f"[{ov_in}:v]scale={target_iw}:-1,format=rgba,"
                    f"fade=t=in:st={st:.3f}:d={fade_d:.3f}:alpha=1,"
                    f"fade=t=out:st={max(st, en - fade_d):.3f}:d={fade_d:.3f}:alpha=1{ov_lbl}"
                )
                x_expr, y_expr = _overlay_xy_expr(ov.get("position", "top_right"), ov.get("animation", "slide_up"), st)
                filter_parts.append(
                    f"{v_main}{ov_lbl}overlay=x='{x_expr}':y={y_expr}:enable='between(t,{st:.3f},{en:.3f})',"
                    f"format=yuv420p{out_lbl}"
                )
                v_main = out_lbl
                image_overlays_rendered += 1
                continue

            text = str(ov.get("headline") or ov.get("text", "")).strip()
            if not text:
                continue
            if not has_pillow:
                overlays_skipped_missing_pillow += 1
                continue

            png_path = tmp_path / f"ov_{ov_i:03d}.png"
            _render_text_overlay_png(ov, width, height, png_path)
            cmd.extend(["-loop", "1", "-t", f"{en + 0.2:.3f}", "-i", str(png_path)])
            ov_in = next_input_idx
            next_input_idx += 1

            x_expr, y_expr = _overlay_xy_expr(ov.get("position", "bottom"), ov.get("animation", "fade"), st)
            ov_lbl = f"[ovf{ov_i}]"
            out_lbl = f"[vov{ov_i}]"
            fade_d = min(0.20, max(0.05, (en - st) / 3.0))
            filter_parts.append(
                f"[{ov_in}:v]format=rgba,fade=t=in:st={st:.3f}:d={fade_d:.3f}:alpha=1,"
                f"fade=t=out:st={max(st, en - fade_d):.3f}:d={fade_d:.3f}:alpha=1{ov_lbl}"
            )
            filter_parts.append(
                f"{v_main}{ov_lbl}overlay=x='{x_expr}':y={y_expr}:enable='between(t,{st:.3f},{en:.3f})',"
                f"format=yuv420p{out_lbl}"
            )
            v_main = out_lbl
            text_overlays_rendered += 1
            if ov_type == "callout_card":
                callout_cards_rendered += 1

        # Mix voiceover, background music, and transition SFX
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

        sfx_mixed = 0
        for s_i, sfx in enumerate(sfx_events):
            off = float(sfx.get("offset_seconds", 0.0))
            if off < 0 or off >= total_dur:
                continue
            s_path = Path(sfx["path"]).expanduser().resolve()
            if not s_path.is_file():
                raise FileNotFoundError(f"SFX file not found: {s_path}")
            cmd.extend(["-i", str(s_path)])
            s_in = next_input_idx
            next_input_idx += 1
            delay_ms = int(round(off * 1000))
            vol = float(sfx.get("volume", 0.45))
            rem = max(0.05, total_dur - off)
            filter_parts.append(
                f"[{s_in}:a]atrim=0:{rem:.3f},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={vol},adelay={delay_ms}|{delay_ms}[asfx{s_i}]"
            )
            mix_labels.append(f"[asfx{s_i}]")
            sfx_mixed += 1

        a_post = f"loudnorm=I={loudness}:TP=-1.5:LRA=11"
        if apply_fades and fade_in > 0:
            a_post += f",afade=t=in:st=0:d={fade_in:.3f}"
        if apply_fades and fade_out > 0:
            a_post += f",afade=t=out:st={max(0.0, total_dur - fade_out):.3f}:d={fade_out:.3f}"

        if len(mix_labels) > 1:
            filter_parts.append(
                "".join(mix_labels) + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2:normalize=0,{a_post}[aout]"
            )
        else:
            filter_parts.append(f"{a_main}{a_post}[aout]")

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
        "layout_mode": layout_mode,
        "clip_count": len(clips),
        "motion_clips_count": motion_clips,
        "transitions_applied": transitions_applied,
        "effects_applied": {
            "color_grade": color_grade if color_applied else None,
            "sharpen": use_sharpen,
            "vignette": use_vignette,
            "progress_bar": use_progress_bar,
            "fade_in_out_seconds": [fade_in, fade_out] if apply_fades else [0.0, 0.0],
        },
        "logo_applied": logo_applied,
        "overlays_rendered": text_overlays_rendered + image_overlays_rendered,
        "text_overlays_rendered": text_overlays_rendered,
        "callout_cards_rendered": callout_cards_rendered,
        "image_overlays_rendered": image_overlays_rendered,
        "overlays_skipped_missing_pillow": overlays_skipped_missing_pillow,
        "sfx_events_mixed": sfx_mixed,
        "transition_used": "xfade" if can_xfade else "cut",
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
