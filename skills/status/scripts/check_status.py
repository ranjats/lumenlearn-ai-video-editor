#!/usr/bin/env python3
"""Report LumenLearn workspace, dependency, and setup/QA readiness."""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REQUIRED_DIRS = (
    "raw-footage", "reference", "assets", "music", "sound",
    "voiceover", "subtitles", "project", "edited-videos", "logs",
)
MARKER = ".lumenlearn-video-workspace.json"
WHISPER_MODULES = ("faster_whisper", "whisper")
LOCAL_TTS_MODULES = ("piper", "kokoro", "TTS", "pyttsx3")


def _probe_binary_version(binary: str) -> dict:
    """Check whether a CLI binary exists on PATH and capture its first version line."""
    exe = shutil.which(binary)
    if not exe:
        return {"status": "NOT_INSTALLED", "path": None, "version": None}
    try:
        proc = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=10)
        line = (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else ""
        status = "PASS" if proc.returncode == 0 else "FAIL"
        return {"status": status, "path": exe, "version": line or None}
    except Exception as exc:
        return {"status": "FAIL", "path": exe, "version": None, "error": str(exc)}


def _check_write_access(workspace: Path) -> dict:
    """Verify workspace write permission without leaving probe files behind."""
    try:
        with tempfile.NamedTemporaryFile(dir=workspace, prefix=".lumenlearn_probe_", delete=True):
            pass
        return {"status": "PASS", "writable": True}
    except Exception as exc:
        return {"status": "FAIL", "writable": False, "error": str(exc)}


def _check_python_env(workspace: Path) -> dict:
    """Inspect active Python runtime, compatible 3.11/3.12 runtimes, and workspace .venv."""
    ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    compat_bins = {
        name: shutil.which(name)
        for name in ("python3.12", "python3.11")
        if shutil.which(name)
    }
    venv_candidates = [
        workspace / ".venv" / "bin" / "python",
        workspace / ".venv" / "Scripts" / "python.exe",
    ]
    venv_python = next((str(p) for p in venv_candidates if p.is_file()), None)
    return {
        "active_executable": sys.executable,
        "active_version": ver,
        "ml_compatibility_warning": sys.version_info >= (3, 14),
        "compatible_python_binaries": compat_bins,
        "workspace_venv_python": venv_python,
    }


def _check_modules(modules: tuple[str, ...], venv_python: str | None) -> dict:
    """Check module availability in workspace .venv (preferred) or active Python."""
    if venv_python:
        code = (
            "import importlib.util, json; "
            f"mods = {list(modules)!r}; "
            "print(json.dumps({m: bool(importlib.util.find_spec(m)) for m in mods}))"
        )
        try:
            proc = subprocess.run([venv_python, "-c", code], capture_output=True, text=True, timeout=15)
            if proc.returncode == 0:
                found = json.loads(proc.stdout)
                installed = [m for m, ok in found.items() if ok]
                return {
                    "status": "NOT_TESTED" if installed else "NOT_INSTALLED",
                    "checked_python": venv_python,
                    "installed_packages": installed,
                }
        except Exception:
            pass

    installed = [m for m in modules if importlib.util.find_spec(m) is not None]
    return {
        "status": "NOT_TESTED" if installed else "NOT_INSTALLED",
        "checked_python": sys.executable,
        "installed_packages": installed,
    }


def _read_json_if_exists(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"error": f"Failed to parse {path.name}: {exc}"}


def _find_latest_qa_report(logs_dir: Path) -> dict | None:
    if not logs_dir.is_dir():
        return None
    candidates = sorted(
        (p for p in logs_dir.rglob("*.json") if p.name != "setup-report.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return None
    latest = candidates[0]
    return {"path": str(latest), "contents": _read_json_if_exists(latest)}


def inspect_status(workspace: Path) -> dict:
    """Collect workspace, binary, Python, speech package, and report status."""
    present = [d for d in REQUIRED_DIRS if (workspace / d).is_dir()]
    missing = [d for d in REQUIRED_DIRS if not (workspace / d).is_dir()]
    folders_status = "PASS" if not missing else "FAIL"

    py_info = _check_python_env(workspace)
    venv_py = py_info["workspace_venv_python"]
    setup_report = _read_json_if_exists(workspace / "logs" / "setup-report.json")

    whisper = _check_modules(WHISPER_MODULES, venv_py)
    tts = _check_modules(LOCAL_TTS_MODULES, venv_py)
    if setup_report and isinstance(setup_report.get("checks"), dict):
        for key, target in (("whisper", whisper), ("tts", tts)):
            recorded = setup_report["checks"].get(key)
            if isinstance(recorded, dict) and recorded.get("status"):
                target["last_smoke_test_status"] = recorded["status"]

    return {
        "workspace": str(workspace),
        "platform": platform.platform(),
        "write_access": _check_write_access(workspace),
        "folders": {
            "status": folders_status,
            "present": present,
            "missing": missing,
            "marker_exists": (workspace / MARKER).is_file(),
        },
        "tools": {
            "ffmpeg": _probe_binary_version("ffmpeg"),
            "ffprobe": _probe_binary_version("ffprobe"),
            "git": _probe_binary_version("git"),
        },
        "python": py_info,
        "capabilities": {
            "whisper": whisper,
            "local_tts": tts,
            "renderer_sample": (
                setup_report.get("checks", {}).get("ffmpeg_render_smoke")
                if isinstance(setup_report, dict) and isinstance(setup_report.get("checks"), dict)
                else {"status": "NOT_TESTED"}
            ),
        },
        "reports": {
            "setup_report_path": str(workspace / "logs" / "setup-report.json")
            if (workspace / "logs" / "setup-report.json").is_file()
            else None,
            "setup_report": setup_report,
            "latest_qa_report": _find_latest_qa_report(workspace / "logs"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Path to the user-selected video project workspace.")
    args = parser.parse_args()

    workspace = Path(args.workspace).expanduser().resolve()
    if not workspace.is_dir():
        print(json.dumps({"status": "FAIL", "error": f"Workspace directory not found: {workspace}"}, indent=2))
        return 2

    print(json.dumps(inspect_status(workspace), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
