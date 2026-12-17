#!/usr/bin/env python3
"""Run non-destructive dependency smoke tests and optionally write setup-report.json."""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def _select_python(workspace: Path, explicit_python: str | None) -> str:
    if explicit_python:
        return str(Path(explicit_python).expanduser().resolve())
    for candidate in (
        workspace / ".venv" / "bin" / "python",
        workspace / ".venv" / "Scripts" / "python.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _smoke_ffmpeg_render() -> dict:
    """Render a 1-second synthetic MP4 in a temp directory and verify it via ffprobe."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg:
        return {"status": "NOT_INSTALLED", "detail": "ffmpeg not found on PATH"}
    if not ffprobe:
        return {"status": "NOT_INSTALLED", "detail": "ffprobe not found on PATH"}

    with tempfile.TemporaryDirectory(prefix="lumenlearn_smoke_") as tmp:
        out_mp4 = Path(tmp) / "smoke.mp4"
        render_cmd = [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=640x360:d=1:r=30",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "1", "-pix_fmt", "yuv420p", "-shortest", str(out_mp4),
        ]
        render_proc = subprocess.run(render_cmd, capture_output=True, text=True, timeout=30)
        if render_proc.returncode != 0 or not out_mp4.is_file():
            return {
                "status": "FAIL",
                "detail": "FFmpeg synthetic sample render failed",
                "stderr": render_proc.stderr.strip(),
            }

        probe_cmd = [
            ffprobe, "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,width,height",
            "-of", "json", str(out_mp4),
        ]
        probe_proc = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=15)
        if probe_proc.returncode != 0:
            return {
                "status": "FAIL",
                "detail": "ffprobe failed on synthetic sample render",
                "stderr": probe_proc.stderr.strip(),
            }
        data = json.loads(probe_proc.stdout or "{}")
        streams = data.get("streams", [])
        fmt = data.get("format", {})
        try:
            duration = float(fmt.get("duration", 0))
        except (TypeError, ValueError):
            duration = 0.0
        has_video = any(s.get("codec_type") == "video" for s in streams)
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        if not (has_video and has_audio and duration > 0):
            return {"status": "FAIL", "detail": "Synthetic render missing video/audio stream or duration"}
        return {
            "status": "PASS",
            "detail": "Synthetic 1s MP4 rendered and verified with ffprobe",
            "duration_seconds": round(duration, 3),
        }


def _check_python_module(python_exe: str, modules: tuple[str, ...]) -> dict:
    """Check whether any module in `modules` is importable without downloading models."""
    code = (
        "import importlib, json; "
        f"mods = {list(modules)!r}; "
        "found = []; errs = {}; "
        "\nfor m in mods:\n"
        "  try:\n"
        "    importlib.import_module(m); found.append(m)\n"
        "  except Exception as e:\n"
        "    errs[m] = str(e)\n"
        "print(json.dumps({'found': found, 'errors': errs}))"
    )
    proc = subprocess.run([python_exe, "-c", code], capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        return {"status": "FAIL", "python": python_exe, "stderr": proc.stderr.strip()}
    info = json.loads(proc.stdout or "{}")
    if info.get("found"):
        return {
            "status": "NOT_TESTED",
            "python": python_exe,
            "importable": info["found"],
            "detail": "Package imports cleanly, but real transcription/synthesis smoke test was not executed here to avoid unexpected model downloads.",
        }
    return {
        "status": "NOT_INSTALLED",
        "python": python_exe,
        "importable": [],
        "detail": f"None of {list(modules)} are installed in {python_exe}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Path to the user-selected video project workspace.")
    parser.add_argument("--python", default=None, help="Optional Python executable to inspect for Whisper/TTS.")
    parser.add_argument("--write-report", action="store_true",
                        help="Write result JSON to <workspace>/logs/setup-report.json if logs/ exists.")
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    if not workspace.is_dir():
        print(json.dumps({"ok": False, "error": f"Workspace directory not found: {workspace}"}, indent=2))
        return 2

    python_exe = _select_python(workspace, args.python)
    report = {
        "product": "LumenLearn AI Video Editor",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace),
        "platform": platform.platform(),
        "python_checked": python_exe,
        "checks": {
            "ffmpeg_render_smoke": _smoke_ffmpeg_render(),
            "whisper": _check_python_module(python_exe, ("faster_whisper", "whisper")),
            "tts": _check_python_module(python_exe, ("piper", "kokoro", "TTS", "pyttsx3")),
        },
    }

    if args.write_report:
        logs_dir = workspace / "logs"
        if not logs_dir.is_dir():
            print(json.dumps({"ok": False, "error": f"Missing logs directory: {logs_dir}"}, indent=2))
            return 2
        report_path = logs_dir / "setup-report.json"
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["report_path"] = str(report_path)

    print(json.dumps(report, indent=2))
    return 0 if report["checks"]["ffmpeg_render_smoke"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
