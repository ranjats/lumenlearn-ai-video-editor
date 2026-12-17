#!/usr/bin/env python3
"""Transcribe local audio/video speech using installed Whisper packages into SRT + JSON."""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path


def _format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _write_srt(segments: list[dict], srt_path: Path) -> None:
    blocks = []
    for idx, seg in enumerate(segments, start=1):
        start = _format_srt_timestamp(seg["start"])
        end = _format_srt_timestamp(seg["end"])
        text = seg["text"].strip()
        if text:
            blocks.append(f"{idx}\n{start} --> {end}\n{text}\n")
    srt_path.write_text("\n".join(blocks), encoding="utf-8")


def _select_python(workspace: Path | None, explicit_python: str | None) -> str:
    if explicit_python:
        return str(Path(explicit_python).expanduser().resolve())
    if workspace:
        for candidate in (
            workspace / ".venv" / "bin" / "python",
            workspace / ".venv" / "Scripts" / "python.exe",
        ):
            if candidate.is_file():
                return str(candidate)
    return sys.executable


def _run_in_target_python(python_exe: str, media_path: Path, model_name: str, language: str | None) -> dict:
    script = (
        "import importlib.util, json, sys\n"
        "media, model_name, lang = sys.argv[1], sys.argv[2], (sys.argv[3] or None)\n"
        "if importlib.util.find_spec('faster_whisper'):\n"
        "    from faster_whisper import WhisperModel\n"
        "    model = WhisperModel(model_name, device='cpu', compute_type='int8')\n"
        "    segs, info = model.transcribe(media, language=lang)\n"
        "    out = [{'start': round(s.start, 3), 'end': round(s.end, 3), 'text': s.text.strip()} for s in segs]\n"
        "    print(json.dumps({'status': 'PASS', 'engine': 'faster_whisper', 'language': info.language, 'segments': out}))\n"
        "elif importlib.util.find_spec('whisper'):\n"
        "    import whisper\n"
        "    model = whisper.load_model(model_name)\n"
        "    res = model.transcribe(media, language=lang)\n"
        "    out = [{'start': round(float(s['start']), 3), 'end': round(float(s['end']), 3), 'text': s['text'].strip()} for s in res.get('segments', [])]\n"
        "    print(json.dumps({'status': 'PASS', 'engine': 'openai-whisper', 'language': res.get('language'), 'segments': out}))\n"
        "else:\n"
        "    print(json.dumps({'status': 'NOT_INSTALLED', 'error': 'Neither faster_whisper nor whisper is installed.'}))\n"
    )
    proc = subprocess.run(
        [python_exe, "-c", script, str(media_path), model_name, language or ""],
        capture_output=True, text=True, timeout=600,
    )
    if proc.returncode != 0 and not proc.stdout.strip():
        return {"status": "FAIL", "error": proc.stderr.strip() or f"Process exited {proc.returncode}"}
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return {"status": "FAIL", "error": proc.stdout + "\n" + proc.stderr}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to local video or audio file.")
    parser.add_argument("--out-dir", required=True, help="Directory where subtitles.srt and transcript.json are written.")
    parser.add_argument("--workspace", default=None, help="Optional workspace root to auto-detect .venv.")
    parser.add_argument("--python", default=None, help="Optional Python executable with Whisper installed.")
    parser.add_argument("--model", default="base", help="Whisper model size/name (default: base).")
    parser.add_argument("--language", default=None, help="Optional ISO language code (e.g., en).")
    args = parser.parse_args()

    media_path = Path(args.input).expanduser().resolve()
    if not media_path.is_file():
        print(json.dumps({"status": "FAIL", "error": f"Input file not found: {media_path}"}, indent=2))
        return 2

    ws = Path(args.workspace).expanduser().resolve() if args.workspace else None
    python_exe = _select_python(ws, args.python)
    result = _run_in_target_python(python_exe, media_path, args.model, args.language)

    if result.get("status") == "NOT_INSTALLED":
        print(json.dumps(result, indent=2))
        return 3
    if result.get("status") != "PASS":
        print(json.dumps(result, indent=2))
        return 1

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    srt_path = out_dir / "subtitles.srt"
    json_path = out_dir / "transcript.json"

    segments = result.get("segments", [])
    _write_srt(segments, srt_path)
    payload = {
        "status": "PASS",
        "engine": result.get("engine"),
        "language": result.get("language"),
        "input": str(media_path),
        "srt_path": str(srt_path),
        "segment_count": len(segments),
        "segments": segments,
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": "PASS",
        "engine": payload["engine"],
        "language": payload["language"],
        "segment_count": payload["segment_count"],
        "srt_path": str(srt_path),
        "transcript_path": str(json_path),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
