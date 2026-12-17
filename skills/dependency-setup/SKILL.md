---
name: dependency-setup
description: Detect and configure local video, speech, and rendering dependencies.
user-invocable: false
---

# Dependency Setup

Detect OS/architecture and existing tools before installing. Prefer isolated project-local environments (`<workspace>/.venv`) and pinned, compatible dependencies. FFmpeg/FFprobe, local Whisper transcription, local TTS, and a verified renderer are target capabilities. Check Python/package compatibility before choosing versions; do not assume Python 3.14 works with every ML package (prefer Python 3.11/3.12 when available).

Run [smoke_test.py](./scripts/smoke_test.py) (`skills/dependency-setup/scripts/smoke_test.py` inside the plugin) using the verified Python 3 executable to verify real FFmpeg sample rendering and inspect Whisper/TTS readiness:
`<python> "<skill-dir>/scripts/smoke_test.py" --workspace "<absolute-selected-workspace>" --write-report`

Run genuine transcription and synthesis smoke tests before marking Whisper or TTS as `PASS`. Avoid system-wide PATH edits and privileged changes. Never install a cloud API requirement as if it were local.
