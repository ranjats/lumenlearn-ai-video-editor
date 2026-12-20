---
name: media-analysis
description: Inspect selected footage and reference media, scenes, audio, and speech using locally verified tools.
user-invocable: false
---

# Media Analysis

Use the bundled Python helpers inside this Skill directory (`skills/media-analysis/scripts/`) with the verified Python 3 executable:

1. **Inventory candidate files:** Run [inspect_media.py](./scripts/inspect_media.py):
   `<python> "<skill-dir>/scripts/inspect_media.py" --workspace "<absolute-selected-workspace>" --kind all`
   This inventories `raw-footage/`, `reference/`, `assets/`, `music/`, `sound/`, `voiceover/`, and `subtitles/`.
2. **Analyze selected reference video(s)/image(s):** Run [analyze_reference.py](./scripts/analyze_reference.py):
   `<python> "<skill-dir>/scripts/analyze_reference.py" --reference "<absolute-ref-path>" --frames-dir "<workspace>/logs/<video-project-name>/ref-frames" --out "<workspace>/project/<video-project-name>/reference-style.json"`
   Combine the measured style metrics (resolution, aspect ratio, FPS, cut pacing, audio loudness) with visual review of the extracted frames (subtitle placement, graphics, transitions) to infer reference roles while allowing user correction. Treat references as creative guidance, not assets to copy.
3. **Analyze selected raw footage:** Run [analyze_footage.py](./scripts/analyze_footage.py):
   `<python> "<skill-dir>/scripts/analyze_footage.py" --input "<absolute-footage-path>" --out "<workspace>/project/<video-project-name>/footage-analysis.json"`
   Preserve source media read-only.
4. **Transcribe speech (when Whisper is installed):** Run [transcribe.py](./scripts/transcribe.py):
   `<python> "<skill-dir>/scripts/transcribe.py" --input "<absolute-footage-path>" --out-dir "<workspace>/subtitles/<video-project-name>" --workspace "<absolute-selected-workspace>"`
   Mark unavailable analyses explicitly (`NOT_INSTALLED` / `NOT_TESTED`) rather than guessing.
