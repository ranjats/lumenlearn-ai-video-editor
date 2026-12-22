# LumenLearn AI Video Editor

A local-first Google Antigravity plugin for **reference-driven AI video editing**. Provide your raw footage and an optional reference video (or image), and LumenLearn analyzes the reference's framing, pacing, cuts, and loudness to build an editable timeline, render a polished MP4 locally with FFmpeg, and verify output quality.

---

## Prerequisites

- **Required:**
  - [Google Antigravity](https://antigravity.google) (Desktop App, IDE, or `agy` CLI)
  - **Python 3.10+** (`python3` on macOS/Linux, `python` on Windows)
  - **FFmpeg & FFprobe** available on your system `PATH`
- **Optional (for speech-to-text subtitles):**
  - `faster-whisper` or `openai-whisper` installed locally (recommended inside a project `<workspace>/.venv` using **Python 3.11 or 3.12**, as some ML packages do not yet ship wheels for Python 3.14+)
  - An FFmpeg build with `libass` (`subtitles` filter) if you want hardcoded burned-in captions; otherwise, `.srt` files are soft-muxed into the MP4 as a toggleable `mov_text` track and saved alongside the export.

### Quick Prerequisite Check

```bash
python3 --version
ffmpeg -version
ffprobe -version
```

---

## Step 1: Install the Plugin in Antigravity

### First: Install Antigravity CLI (`agy`) if Not Installed

Skip this if you already have `agy` (`agy --version` works) or prefer **Option C (Manual Install)** below.

- **macOS / Linux:**
  ```bash
  curl -fsSL https://antigravity.google/cli/install.sh | bash
  ```
- **Windows (PowerShell):**
  ```powershell
  irm https://antigravity.google/cli/install.ps1 | iex
  ```
- **Windows (CMD):**
  ```cmd
  curl -fsSL https://antigravity.google/cli/install.cmd -o install.cmd && install.cmd && del install.cmd
  ```

Verify `agy` is available (open a new terminal window if needed):

```bash
agy --version
```

Choose **one** of the plugin installation methods below.

### Option A — Install from GitHub (using `agy` CLI)

Install directly from GitHub:

```bash
agy plugin install https://github.com/ranjats/lumenlearn-ai-video-editor
```

### Option B — Install from a Local Clone (using `agy` CLI)

Clone or download this repository, then run from inside the plugin root directory:

```bash
agy plugin validate --strict .
agy plugin install .
agy plugin list
```

### Option C — Manual Install (if `agy` CLI is not available)

Copy this entire plugin folder (`plugin.json`, `skills/`, `README.md`, `LICENSE`, `CHANGELOG.md`) into one of Antigravity's plugin directories:

- **Global install (recommended — works across all video projects):**
  - **macOS / Linux:** `~/.gemini/config/plugins/lumenlearn-ai-video-editor/`
  - **Windows:** `%USERPROFILE%\.gemini\config\plugins\lumenlearn-ai-video-editor\`
- **Single-project install:**
  - `<your-video-project>/.agents/plugins/lumenlearn-ai-video-editor/`

### Verify Installation

Open Antigravity and check **Plugins / Customizations > Installed** for **LumenLearn AI Video Editor**. Antigravity namespaces plugin commands under the plugin name (to avoid colliding with built-in commands like `/help` and `/status`), exposing:

- `/lumenlearn-ai-video-editor:install` — Initialize and verify a video project workspace
- `/lumenlearn-ai-video-editor:edit` — Analyze footage & references, build an editable timeline, render, and run QA
- `/lumenlearn-ai-video-editor:status` — Report workspace, tool, and QA readiness
- `/lumenlearn-ai-video-editor:help` — Show the quick-start workflow

*(Four internal helper Skills — `dependency-setup`, `media-analysis`, `video-edit-orchestrator`, and `editing-render-qa` — are marked `user-invocable: false` so they support workflows without cluttering your `/` menu.)*

---

## Step 2: Initialize Your Video Project Workspace

1. **Create or open a separate folder for your video project** in Antigravity (close the cloned `lumenlearn-ai-video-editor` plugin folder first — `/lumenlearn-ai-video-editor:install` intentionally refuses to run inside the plugin directory itself).
2. Run:
   ```text
   /lumenlearn-ai-video-editor:install
   ```
3. The installer verifies write access, creates the 10 workspace folders below (plus `.lumenlearn-video-workspace.json`), runs an FFmpeg sample render smoke test, checks Whisper/TTS readiness, and writes `logs/setup-report.json`.

### Workspace Folder Layout

| Folder | Purpose |
| :--- | :--- |
| `raw-footage/` | Put your original video/audio recordings here (kept read-only) |
| `reference/` | Put optional reference video(s) or image(s) whose style/pacing you want to follow |
| `assets/` | Optional logos, overlays, or graphics |
| `music/` | Optional background music tracks |
| `sound/` | Optional sound effects |
| `voiceover/` | Optional recorded or synthesized narration audio |
| `subtitles/` | Existing `.srt` files and Whisper-generated transcripts/captions |
| `project/` | Editable per-video `timeline.json`, analyses, and `render-manifest.json` |
| `edited-videos/` | Final exported videos (`edited-videos/<project-name>/final.mp4`) |
| `logs/` | Setup reports, extracted reference frames, and render `qa-report.json` |

---

## Step 3: Add Your Footage and Optional Reference

1. Drop one or more raw recordings (`.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`, `.m4v`) into `raw-footage/`.
2. *(Optional)* Drop one or more style references (videos or images) into `reference/`.
3. *(Optional)* Add background music to `music/`, narration to `voiceover/`, or captions to `subtitles/`.

---

## Step 4: Edit Your Video

1. In Antigravity chat inside your initialized video workspace, run:
   ```text
   /lumenlearn-ai-video-editor:edit
   ```
2. Follow the guided workflow:
   - **Footage selection:** If multiple files exist in `raw-footage/`, choose which file(s) to edit and whether to keep them separate or combine them.
   - **Reference selection & role review:** Choose which file(s) in `reference/` to use. The plugin measures the reference's aspect ratio (`16:9`, `9:16`, `1:1`, `4:5`), FPS, shot pacing (`fast`/`medium`/`slow`), loudness, and visual stats, and extracts sample frames so the AI can align pacing, framing, and style without copying copyrighted assets.
   - **Footage analysis & transcription:** Silent gaps and scene cuts are detected automatically (`analyze_footage.py`), and local Whisper (`transcribe.py`) generates `.srt` captions when installed.
   - **Editable timeline & rendering:** An editable `project/<project-name>/timeline.json` is generated (`build_timeline.py`) and rendered (`render_timeline.py`) to `edited-videos/<project-name>/final.mp4` without overwriting existing projects.
   - **Quality assurance:** `verify_render.py` checks video/audio streams, A/V sync alignment, black frames, and audio levels, saving `logs/<project-name>/qa-report.json`.

### Output Files Per Edit

```text
<your-video-workspace>/
├── edited-videos/<project-name>/final.mp4
├── project/<project-name>/
│   ├── reference-style.json
│   ├── footage-analysis.json
│   ├── timeline.json          # Edit and re-render anytime
│   └── render-manifest.json
├── subtitles/<project-name>/  # Generated .srt + transcript.json (when Whisper is installed)
└── logs/<project-name>/
    ├── ref-frames/            # Extracted reference keyframes
    └── qa-report.json
```

---

## Step 5: Check Status Anytime

Run `/lumenlearn-ai-video-editor:status` to inspect:
- Workspace path, write access, and folder presence
- `ffmpeg`, `ffprobe`, and `git` versions
- Active Python version and Python `3.11`/`3.12` / `.venv` availability
- Whisper and local TTS status (`PASS`, `FAIL`, `NOT_INSTALLED`, or `NOT_TESTED`)
- Latest `setup-report.json` and `qa-report.json`

Run `/lumenlearn-ai-video-editor:help` anytime for an in-chat summary.

---

## Bundled Scripts Reference

All scripts use Python's standard library plus `ffmpeg`/`ffprobe` and live inside their owning Skill directory:

- `install`: [bootstrap.py](./skills/install/scripts/bootstrap.py) — creates and verifies workspace folders safely (refuses to run inside a plugin or skill directory).
- `status`: [check_status.py](./skills/status/scripts/check_status.py) — checks workspace readiness, tools, Python compatibility, and reports.
- `dependency-setup`: [smoke_test.py](./skills/dependency-setup/scripts/smoke_test.py) — renders and verifies a synthetic 1-second MP4 via FFmpeg/FFprobe, inspects Whisper/TTS importability, and writes `logs/setup-report.json`.
- `media-analysis`:
  - [inspect_media.py](./skills/media-analysis/scripts/inspect_media.py) — inventories `raw-footage/`, `reference/`, `assets/`, `music/`, `sound/`, `voiceover/`, and `subtitles/` with `ffprobe` metadata.
  - [analyze_reference.py](./skills/media-analysis/scripts/analyze_reference.py) — measures reference resolution, aspect ratio, FPS, cut pacing, motion energy, loudness, visual stats, and extracts sample frames.
  - [analyze_footage.py](./skills/media-analysis/scripts/analyze_footage.py) — detects silence intervals, scene changes, loudness, and active keep-segments.
  - [transcribe.py](./skills/media-analysis/scripts/transcribe.py) — runs local Whisper (`faster-whisper` or `whisper`) to emit `.srt` and `transcript.json`.
- `editing-render-qa`:
  - [build_timeline.py](./skills/editing-render-qa/scripts/build_timeline.py) — generates editable `project/<name>/timeline.json` guided by footage analysis, reference style, optional `--layout` (`split_vertical`, `split_horizontal`, `pip_*`) + `--secondary`, `--broll`, `--logo`, `--sticker`, `--callout`, `--sfx`, `--music`, `--voiceover`, `--subtitles`, and `--title`.
  - [render_timeline.py](./skills/editing-render-qa/scripts/render_timeline.py) — renders `timeline.json` via FFmpeg (split-screen & PiP layouts, `push_in`/`pull_out`/`pan_left`/`pan_right`/`punch_in` motion, per-clip `xfade` transitions, color grading, `unsharp`/`vignette`, animated progress bar, corner `logo` watermarks, animated PNG `image_overlay` stickers, Pillow animated `callout_card` / title / caption overlays, transition `sfx_events` + music/voiceover mixing, loudness normalization, and subtitles).
- `edit`: [verify_render.py](./skills/edit/scripts/verify_render.py) — verifies rendered output streams, A/V duration alignment, non-black frames, and audio levels, and saves `qa-report.json`.

---

## Plugin & Workspace Isolation + Privacy

- **Separation:** The plugin source/install directory stays immutable during normal editing; all media, timelines, exports, and logs stay inside your open video workspace.
- **No-overwrite safety:** `build_timeline.py` and `render_timeline.py` refuse to overwrite an existing project's `timeline.json` or `final.mp4` unless `--overwrite` is explicitly passed.
- **Local-first privacy:** Media is processed locally by default. Never upload footage, audio, or project files to cloud services without explicit user consent.

---

## Troubleshooting

- **`python: command not found` (macOS/Linux):** Use `python3` instead of `python` when running scripts manually.
- **Whisper / TTS install fails on Python 3.14:** Create your project `.venv` with Python 3.11 or 3.12 (for example, `python3.12 -m venv .venv`) before installing speech packages.
- **Sandbox blocks `pip install` or model downloads:** Antigravity's default terminal sandbox disables network access; approve running the setup install outside the sandbox when prompted, or preinstall Whisper/TTS into `<workspace>/.venv`.
- **Subtitles are soft-muxed instead of burned into video:** Your `ffmpeg` build does not include `libass` (`subtitles` filter). Video players (VLC, QuickTime, YouTube) still read the muxed `mov_text` track and sidecar `.srt`; install an `ffmpeg` build with `libass` if you require hardcoded captions.

---

## Current Verification Status

This package uses the native Antigravity plugin directory structure, valid JSON in `plugin.json`, and locally tested Python helper scripts (`bootstrap.py`, `check_status.py`, `smoke_test.py`, `inspect_media.py`, `analyze_reference.py`, `analyze_footage.py`, `transcribe.py`, `build_timeline.py`, `render_timeline.py`, `verify_render.py`) verified against synthetic FFmpeg reference + raw video end-to-end runs. Antigravity CLI validation (`agy plugin validate --strict .`), remote GitHub installation (`agy plugin install https://github.com/ranjats/lumenlearn-ai-video-editor`), real Whisper/TTS model runs, and end-to-end editing on real user footage in an Antigravity host with `agy` available must still be run before calling a public release production-ready.

## Release & Verification Checklist

- [x] Configure public GitHub repository URL (`https://github.com/ranjats/lumenlearn-ai-video-editor`) in `README.md` and `plugin.json`.
- [ ] Optionally add a square `assets/logo.svg` (>= 128x128) and `"logo": "assets/logo.svg"` in `plugin.json` for Antigravity UI cards.
- [ ] Run `agy plugin validate --strict .` in an environment with the Antigravity CLI installed.
- [ ] Test `agy plugin install https://github.com/ranjats/lumenlearn-ai-video-editor` on a clean machine.
