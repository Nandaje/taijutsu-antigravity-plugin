# Taijutsu Plugin for Antigravity

A native Antigravity plugin for **bulk episode video-to-video restyling** — combining a local FastAPI + MCP App studio UI with Antigravity's connected media engines (**Nano Banana** `image-generator`, **Higgsfield** `nano_banana_3` fallback, and **Kling AI** `kling-video-v4_0` / `v4_0_flash` Omni-Ref & `v4_5_preview` I2V).

## Features
- **Side Pane & Full-Page Sidebar Studio UI:** Open **Taijutsu** from the side pane `+` menu or left sidebar with live WebSocket state sync.
- **6-Step Guided Episode Pipeline:**
  1. **Setup & Models** — Auto-initialize all 8 workspace folders (`RAW FILES/`, `REF/`, `CHARACTER_SHEETS/`, `CHARACTER_SCALE/`, `ASSET_SHEETS/`, `LANDSCAPE_SHEETS/`, `WORK/`, `OUTPT/`), configure resolution/wave size/lip-sync lock, and set the Episode Priority Prompt.
  2. **Cast, Assets, Landscapes & Scale Studio** — Manage Character Bible descriptors, turnaround sheets, asset sheets, outdoor landscape sheets, and height lineup sheets with 1-click Auto-Scan dispatch to Antigravity chat.
  3. **Smart Proxy Prep** — Resolution-agnostic FFmpeg GPU (`CUDA`/`NVENC`) smart proxy encoding, `< 3.00s` freeze-frame + silence padding, `> 30s`/cut detection, and 3×3 contact-sheet extraction.
  4. **Contact-Sheet Frame Picker** — Pick 3–9 sharp frames per clip with Face Anchor (`img_1`), Talking (Lip-Sync) closed+open mouth hints, Kling 10-image slot guard, and keyboard shortcuts (`1–9`, `←`/`→`).
  5. **Stream Restyle** — Overlap Nano Banana / Higgsfield restyling with concurrent Kling Omni-Ref jobs, Pre-Kling Review Gate, and Blocked/Failed clip recovery (`Auto-Clothe` / `I2V Fallback`).
  6. **QC & Deliver (`OUTPT/`)** — Synchronized dual `<video>` Before/After wipe (`Space`, `-1f/+1f`, timeline scrubber, audio toggle), Approve/Flag triage, safe `Clean Approved WORK/ Cache`, and dual-provider (Kling + Higgsfield) credit ledger export.
- **Direct Chat Dispatch:** Trigger **Auto-Scan**, **Generate Turnaround**, **Auto-Sync Scale**, **Run Wave**, **Approve → Send to Kling**, **Recover Blocked**, and **Re-Style Flagged** straight into your active Antigravity conversation.
- **Resume-Safe & Zero Double-Billing:** Persists per-clip metadata (`WORK/<stem>/clip_meta.json`) and master state (`WORK/_taijutsu_state.json`) atomically so multi-day 215+ clip episodes resume cleanly.

## MCP Server & Tools (`taijutsu_studio`)
- `open_taijutsu` — Opens or refreshes the embedded Taijutsu Studio UI.
- `taijutsu_action` — Runs workspace, folder, cast/asset/landscape/scale, settings, and report actions.
- `prep_wave` — Runs parallel FFmpeg smart proxy & 3×3 contact-sheet prep for the active wave.
- `record_clip_result` — Atomically records clip submissions, `generationId`s, outputs, QC verdicts, and credit usage.

## Portable Installation
See `INSTALL.md` in `taijutsu-antigravity-plugin.zip` (run `install.ps1` on Windows or `install.sh` on macOS/Linux) to install on any Antigravity machine with `uv`.
