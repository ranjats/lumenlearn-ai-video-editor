---
name: edit
description: Edit selected footage using optional visual references, then deliver a checked, editable video project.
user-invocable: true
---

# /lumenlearn-ai-video-editor:edit

1. Reuse the workspace selected during `/lumenlearn-ai-video-editor:install`; if unavailable, detect the currently opened project. Never use a hardcoded home-directory path.
2. Run checks from the `status` Skill (`/lumenlearn-ai-video-editor:status`). If setup is incomplete, invoke the `install` / `dependency-setup` workflow before editing.
3. Inventory all candidate media (`raw-footage/`, `reference/`, `assets/`, `music/`, `sound/`, `voiceover/`, `subtitles/`) by running `skills/media-analysis/scripts/inspect_media.py --workspace "<absolute-selected-workspace>" --kind all` with the verified Python 3 executable. For each footage file, show filename, duration, resolution, frame rate, file size, and available audio streams.
4. If there is exactly one usable footage file, select it by default. If there are multiple files, show the inventory and ask the user which file(s) to edit (and which should act as B-roll cutaways if applicable). Never arbitrarily choose one.
5. If multiple footage files are selected, ask whether to edit them as separate videos or combine them into one video unless the user's intent is already clear.
6. Inventory every supported reference file in `reference/`. Show a selectable list of reference videos/images with available metadata. Let the user select one, multiple, or all references; do not silently assume every reference must be used.
7. Run `skills/media-analysis/scripts/analyze_reference.py` on each selected reference to measure aspect ratio, FPS, shot pacing, color/luma/saturation stats, and audio loudness, and extract keyframes to `logs/<video-project-name>/ref-frames/`. **Visually inspect those extracted frames** (plus any reference image) so you also capture visual style cues (framing/zooms, text/subtitle placement, transitions, graphics/B-roll, mood). Infer likely roles and allow the user to correct them.
8. Treat references as creative guidance, not material to copy frame-by-frame. Do not reproduce copyrighted assets, logos, music, or exact sequences without permission.
9. Run `skills/media-analysis/scripts/analyze_footage.py` (silence, scenes, loudness, keep-segments) and `skills/media-analysis/scripts/transcribe.py` (when local Whisper is available) on selected footage. Keep source media read-only.
10. Generate a proposed edit plan from the selected footage and references. Ask for confirmation only when a meaningful creative choice cannot be inferred; otherwise proceed with clearly stated assumptions.
11. Give each video/edit job its own safe project name and separate output directories:
    - Final MP4: `edited-videos/<video-project-name>/`
    - Editable project/timeline: `project/<video-project-name>/`
    - Subtitles: `subtitles/<video-project-name>/`
    - QA reports and logs: `logs/<video-project-name>/`
12. Before writing outputs, check whether the target project directory already exists. Never overwrite or delete existing outputs without explicit approval. Use a new project name or ask the user.
13. **Always** build and render via the bundled scripts — never replace `render_timeline.py` with ad-hoc FFmpeg commands that only attach captions or copy the raw stream. Run `skills/editing-render-qa/scripts/build_timeline.py` (passing `--reference-profile`, `--footage-analysis`, and optional `--layout`, `--secondary`, `--broll`, `--logo`, `--sticker`, `--callout`, `--sfx`, `--title`, `--subtitles`, `--music`, `--voiceover`), then **review and customize `project/<video-project-name>/timeline.json`** based on visual inspection of `ref-frames/`:
    - Layout mode (`layout.mode`: `single`, `split_vertical`, `split_horizontal`, `pip_bottom_right`, `pip_bottom_left`, `pip_top_right` with `layout.secondary_source`).
    - Per-clip `motion` (`push_in`, `pull_out`, `pan_left`, `pan_right`, `punch_in`, `none`), `zoom_factor`, and `speed` (`0.5`–`2.0`).
    - Per-clip `transition_after` (`smoothleft`, `slideleft`, `zoomin`, `fadewhite`, `fadeblack`, `dissolve`, `circleopen`, `wipeleft`, etc. via FFmpeg `xfade`).
    - `render_settings.effects` (`color_grade`, `sharpen`, `vignette`, `progress_bar`) and `overlays` (`callout_card` pop-up cards, `lower_third`, `title`, `image_overlay`, `caption`).
    - If the reference includes advanced 3D/rotoscoped/AE motion graphics that FFmpeg cannot reproduce natively, tell the user clearly what was matched vs. what requires manual compositing.
    Render via `skills/editing-render-qa/scripts/render_timeline.py` (keeping the plugin source immutable), and verify `render-manifest.json` confirms non-empty `motion_clips_count` and `transitions_applied` (for multi-beat edits).
14. Run the bundled QA helper [verify_render.py](./scripts/verify_render.py) (`skills/edit/scripts/verify_render.py` in the plugin) using the verified Python 3 executable (`python3` on macOS/Linux, or `python` on Windows) and an **absolute path** to the rendered video: `<python> "<skill-dir>/scripts/verify_render.py" "<absolute-rendered-video-path>" --report-out "<workspace>/logs/<video-project-name>/qa-report.json"`, along with additional playback checks where available.
15. Repair and rerender correctable failures. Never claim QA passed when a check was unavailable.
16. Deliver the MP4, editable project, `render-manifest.json`, subtitles (if generated), and QA report with exact workspace paths, and clearly summarize **what changed vs. the raw video** (trimmed silences/duration, target resolution/aspect ratio, color grade, motion beats, fades/transitions, audio loudness).

Keep all media local unless the user explicitly approves cloud processing.
