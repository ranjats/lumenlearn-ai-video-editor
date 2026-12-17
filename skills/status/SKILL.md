---
name: status
description: Report workspace, dependency, and skill readiness accurately.
user-invocable: true
---

# /lumenlearn-ai-video-editor:status

Identify the currently selected project workspace, then run [check_status.py](./scripts/check_status.py) (`skills/status/scripts/check_status.py` inside the plugin) using the verified Python 3 executable:
`<python> "<skill-dir>/scripts/check_status.py" --workspace "<absolute-selected-workspace>"`

Report clearly from the output:
- Workspace path and write access.
- Presence of every required media folder.
- FFmpeg/FFprobe availability and versions.
- Python runtime compatibility (noting Python 3.11/3.12 availability if active Python is 3.14+).
- Whisper transcription test status.
- TTS synthesis test status.
- Renderer sample-render status.
- Entry Skill availability (`install`, `edit`, `status`, `help` under `lumenlearn-ai-video-editor`) in the current host.
- Most recent setup and render QA reports.

Separate `PASS`, `FAIL`, `NOT_INSTALLED`, and `NOT_TESTED`. Do not treat a file's presence as proof that a tool works.
