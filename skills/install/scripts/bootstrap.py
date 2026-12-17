#!/usr/bin/env python3
"""Create and verify LumenLearn media folders in a user-selected project workspace."""
from __future__ import annotations
import argparse
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

DIRECTORIES = (
    "raw-footage", "reference", "assets", "music", "sound",
    "voiceover", "subtitles", "project", "edited-videos", "logs",
)
MARKER = ".lumenlearn-video-workspace.json"

def resolve_workspace(raw: str) -> Path:
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Workspace does not exist: {path}")
    if not path.is_dir():
        raise NotADirectoryError(f"Workspace is not a directory: {path}")
    return path

def _ensure_not_plugin_dir(path: Path) -> None:
    """Prevent initializing media folders inside a plugin or skill directory."""
    plugin_root = Path(__file__).resolve().parents[3]
    skill_dir = Path(__file__).resolve().parents[1]
    scripts_dir = Path(__file__).resolve().parent
    if path in (plugin_root, skill_dir, scripts_dir) or any(
        (path / marker).exists()
        for marker in ("plugin.json", ".antigravity-plugin/plugin.json", "SKILL.md")
    ):
        raise RuntimeError(f"Refusing to initialize media workspace inside plugin/skill directory: {path}")


def create_workspace(path: Path) -> dict:
    _ensure_not_plugin_dir(path)
    created, existing = [], []
    for name in DIRECTORIES:
        target = path / name
        if target.exists():
            if not target.is_dir():
                raise RuntimeError(f"Expected a folder but found a file: {target}")
            existing.append(name)
        else:
            target.mkdir(parents=True, exist_ok=False)
            created.append(name)

    manifest = {
        "product": "LumenLearn AI Video Editor",
        "workspace": str(path),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "directories": list(DIRECTORIES),
        "created_directories": created,
    }
    marker = path / MARKER
    marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"workspace": str(path), "created": created, "already_present": existing,
            "verified": all((path / name).is_dir() for name in DIRECTORIES),
            "manifest": str(marker)}

def check_workspace(path: Path) -> dict:
    present = [name for name in DIRECTORIES if (path / name).is_dir()]
    missing = [name for name in DIRECTORIES if not (path / name).is_dir()]
    return {"workspace": str(path), "present": present, "missing": missing,
            "verified": not missing, "manifest_exists": (path / MARKER).is_file()}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True,
                        help="Absolute or relative path to the user-selected/open video project directory.")
    parser.add_argument("--check", action="store_true", help="Check folders without creating them.")
    args = parser.parse_args()
    try:
        workspace = resolve_workspace(args.workspace)
        result = check_workspace(workspace) if args.check else create_workspace(workspace)
        print(json.dumps(result, indent=2))
        return 0 if result["verified"] else 2
    except Exception as exc:
        print(json.dumps({"verified": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
