---
name: help
description: Explain the simple LumenLearn video editing workflow.
user-invocable: true
---

# /lumenlearn-ai-video-editor:help

Explain to the user (noting that Antigravity namespaces plugin commands under `lumenlearn-ai-video-editor:` to avoid collisions with built-in commands like `/help` and `/status`):
1. Open a video project folder in the IDE.
2. Run `/lumenlearn-ai-video-editor:install` once.
3. Put original recordings in `raw-footage/`.
4. Optionally add references to `reference/`, logos/graphics to `assets/`, background music to `music/`, sound effects to `sound/`, narration to `voiceover/`, and `.srt` files to `subtitles/`.
5. Run `/lumenlearn-ai-video-editor:edit` (and use `/lumenlearn-ai-video-editor:status` anytime to check readiness).
6. If multiple footage files exist, select which to edit and whether to keep them separate or combine them. Select one or more references if desired.
7. Each edit gets its own named output folder: final exports in `edited-videos/<video-project-name>/`, editable files in `project/<video-project-name>/`, subtitles in `subtitles/<video-project-name>/`, and reports in `logs/<video-project-name>/`.

If the host supports direct video attachments, the user may attach footage in chat instead. Never tell users to create folders manually; `/lumenlearn-ai-video-editor:install` creates them.
