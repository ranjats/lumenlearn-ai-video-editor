---
name: install
description: Set up LumenLearn video editing in the user's currently opened project workspace.
user-invocable: true
---

# /lumenlearn-ai-video-editor:install

Run setup autonomously with minimal interruptions.

1. Identify the **currently opened user project/workspace directory** from the host IDE's trusted workspace context. Do not infer it from the Skills package location, current home directory, username, or a previous project.
2. If the currently opened directory contains `plugin.json` and `skills/` (i.e., it is the LumenLearn plugin repository itself), **do not run `bootstrap.py` on it** — clearly tell the user to open or create a separate video project folder (via **File > Open Folder...**) and run `/lumenlearn-ai-video-editor:install` there, or ask them for the path of the separate video folder they want initialized. If the host exposes multiple folders or no reliable workspace, ask the user to open/select one project directory. Never create `~/LumenLearn-VideoProjects` or any other arbitrary default.
3. Confirm the selected directory is writable. Locate [bootstrap.py](./scripts/bootstrap.py) inside this Skill's directory (`skills/install/scripts/bootstrap.py` in the plugin) and run it using the verified Python 3 executable (`python3` on macOS/Linux, or `python` on Windows when `python3` is unavailable):
   `<python> "<skill-dir>/scripts/bootstrap.py" --workspace "<absolute-selected-workspace>"`
   Do not rely on changing the working directory into the skill folder, and always pass an explicit `--workspace` path. The script creates `raw-footage/`, `reference/`, `assets/`, `music/`, `sound/`, `voiceover/`, `subtitles/`, `project/`, `edited-videos/`, and `logs/` inside that workspace.
4. Verify all folders with `<python> "<skill-dir>/scripts/bootstrap.py" --workspace "<absolute-selected-workspace>" --check`.
5. Inspect the platform and existing tools. Check FFmpeg/FFprobe, Python runtime, Git, and available rendering options. Do not claim a dependency is installed unless its executable/import check succeeds.
6. Whisper and local TTS are required capabilities. Attempt a compatible, isolated, project-local setup (e.g., inside `<workspace>/.venv/` rather than the plugin directory) only when the host's approved execution mechanism permits it. Prefer Python 3.11/3.12 when the selected speech packages do not support the system Python (such as Python 3.14). Do not make system-wide changes. Run real transcription and synthesis smoke tests before reporting success. If a dependency install requires an OS-level permission, very large model download, sandbox network restriction, or unsupported action, explain the one blocker and ask only for the required approval.
7. Select a renderer only after checking actual availability and running a small sample render via the `dependency-setup` helper (`skills/dependency-setup/scripts/smoke_test.py --workspace "<absolute-selected-workspace>" --write-report`). HyperFrames is one possible composition renderer, not automatically a complete raw-footage editor. Use a verified FFmpeg-based fallback where appropriate; do not invent CLI flags.
8. Verify that the `lumenlearn-ai-video-editor` plugin is enabled and its entry Skills (`install`, `edit`, `status`, `help`) are available in the current host. Do not modify the plugin installation or user global config during workspace setup.
9. Write a setup report to `<workspace>/logs/setup-report.json`, clearly separating passed, failed, skipped, and not-tested checks. Never mark untested capabilities as passed.
10. On successful folder setup, tell the user the exact selected workspace path and ask them to add raw footage to `raw-footage/`. Optional media folders are listed in `/lumenlearn-ai-video-editor:help` (or the `help` Skill).

Privacy: process locally by default. Never upload footage, audio, or project files to cloud services without explicit consent.

Do not ask the user to paste prompts or terminal commands. Do not ask for routine approvals when the host already authorizes project-local actions. If the host blocks an action, explain the specific blocker plainly.
