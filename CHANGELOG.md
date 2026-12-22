# Changelog

## 0.5.0

- Migrated the v0.4.0 Skills bundle to a native Google Antigravity plugin with `plugin.json`.
- Preserved existing Skills and workspace bootstrap behavior.
- Moved helper scripts into their owning Skill directories so Skill-relative script references are valid.
- Expanded `/edit` workflow instructions for multiple source footage files, reference selection and analysis, separate/combined edits, per-video output directories, and no-overwrite behavior.
- Updated documentation for local plugin installation and validation.
- Hardened plugin skills and helper scripts: namespaced command documentation (`/lumenlearn-ai-video-editor:*`), marked internal skills `user-invocable: false`, updated `python3` / path handling, and prevented `bootstrap.py` from initializing inside plugin/skill directories.
- Added deterministic Python helpers for status reporting (`skills/status/scripts/check_status.py`), media inventory (`skills/media-analysis/scripts/inspect_media.py`), and FFmpeg render smoke testing (`skills/dependency-setup/scripts/smoke_test.py`).
- Added deterministic reference-driven editing pipeline: `analyze_reference.py`, `analyze_footage.py`, `transcribe.py`, `build_timeline.py`, `render_timeline.py`, and upgraded `verify_render.py` with A/V sync, black-frame, and audio-level QA checks.
- Upgraded reference-matched editing behavior: added adaptive silence thresholds, luma/contrast/saturation `color_grade` matching, animated `push_in` and `punch_in` zoom beats, video/audio fade-in/out, and friendly plugin-directory workspace guard instructions in `install` / `README.md`.
- Added rich animated transitions and visual effects: reference motion-energy detection, per-clip `xfade` transitions (`zoomin`, `smoothleft`, `slideleft`, `fadewhite`, `dissolve`, `circleopen`, etc.), `pull_out` / `pan_left` / `pan_right` camera motion, per-clip `speed`, `unsharp` / `vignette` / animated progress bar, and animated Pillow RGBA lower-third/caption overlays.
- Wired `assets/` (corner `--logo` watermarks and animated `--sticker` PNG/image overlays), `sound/` (transition `--sfx` audio mixing), and `--broll` cutaway interleaving directly into `inspect_media.py`, `build_timeline.py`, and `render_timeline.py`.
- Added split-screen (`split_vertical`, `split_horizontal`) and Picture-in-Picture (`pip_bottom_right`, `pip_bottom_left`, `pip_top_right`) layouts, animated `--callout` pop-up cards, stronger camera zoom/pan amplitudes, short-segment merging so `xfade` transitions are never dropped, motion-energy pacing fixes in `analyze_reference.py`, and mandatory `render_timeline.py` enforcement in `edit/SKILL.md`.
- Antigravity CLI validation and installation remain pending because `agy` is not available in the build environment.
