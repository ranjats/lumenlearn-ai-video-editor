---
name: editing-render-qa
description: Create an editable timeline/project, render outputs, and verify quality.
user-invocable: false
---

# Editing, Rendering, and QA

Use the bundled deterministic timeline and rendering helpers inside this Skill directory (`skills/editing-render-qa/scripts/`) with the verified Python 3 executable:

1. **Build editable timeline:** Run [build_timeline.py](./scripts/build_timeline.py) from the footage analysis, reference style profile, and optional workspace assets:
   `<python> "<skill-dir>/scripts/build_timeline.py" --workspace "<absolute-selected-workspace>" --project "<video-project-name>" --footage "<absolute-footage-path>" --footage-analysis "<workspace>/project/<video-project-name>/footage-analysis.json" [--reference-profile "<workspace>/project/<video-project-name>/reference-style.json"] [--layout single|split_vertical|split_horizontal|pip_bottom_right|pip_bottom_left|pip_top_right --secondary "<secondary-video>"] [--broll "<broll-video>"] [--logo "<assets-logo>"] [--sticker "<assets-png>@<start>-<end>"] [--callout "<headline>|<subtext>@<start>-<end>"] [--sfx "<sound-sfx>"] [--music "<music-audio>"] [--voiceover "<voiceover-audio>"] [--subtitles "<workspace>/subtitles/<video-project-name>/subtitles.srt"] [--title "Title text"]`
   Inspect and refine `project/<video-project-name>/timeline.json` before rendering (clip trims, layout mode, B-roll interleaving, `motion` presets `push_in`/`pull_out`/`pan_left`/`pan_right`/`punch_in`, `speed`, per-clip `transition_after` `xfade` names, `effects` `vignette`/`sharpen`/`progress_bar`, `logo`, `sfx_events`, and animated `callout_card`/`overlays`). Never overwrite existing outputs without explicit approval.
2. **Render final video:** Run [render_timeline.py](./scripts/render_timeline.py):
   `<python> "<skill-dir>/scripts/render_timeline.py" --timeline "<workspace>/project/<video-project-name>/timeline.json"`
   Verify `render-manifest.json` (including whether subtitles were burned in or soft-muxed based on host `ffmpeg` capabilities).
3. **Run QA verification:** Run the `edit` Skill's [verify_render.py](../edit/scripts/verify_render.py) with `--report-out "<workspace>/logs/<video-project-name>/qa-report.json"` to verify video/audio streams, A/V sync, black-frame absence, and audio levels. Report each check's result and repair correctable issues.
