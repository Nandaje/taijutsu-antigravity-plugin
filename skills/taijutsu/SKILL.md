---
name: taijutsu
description: High-speed, character-consistent bulk video-to-video restyling pipeline using Nano Banana (image-generator, with Higgsfield nano_banana_3 fallback + auto-return) and Kling AI Omni-Ref (kling-video-v4_0 / v4_0_flash, plus kling-video-v4_5_preview I2V fallback). Auto-initializes 7 workspace folders (including CHARACTER_SHEETS, CHARACTER_SCALE, ASSET_SHEETS), runs resolution-agnostic smart proxy + contact-sheet prep, auto-scans episodes for missing cast/assets/scale sheets, enforces Character Bible & lip-sync locks, streams Nano Banana overlapped with concurrent Kling jobs (supporting wave slicing & blocked-upload recovery), trims/saves watermark-free MP4s to OUTPT, and outputs detailed dual-provider (Kling + Higgsfield) time and credit reports. Use when the user asks to bulk restyle videos with Kling and Nano Banana or invokes /taijutsu.
---

# Taijutsu — Bulk episode video-to-video restyling pipeline

Automate bulk video restyling end-to-end with **resolution-agnostic smart proxy prep, episode-wide cast/asset/scale auto-generation, contact-sheet frame picking with lip-sync & identity locks, and true per-clip streaming** so image restyling and Kling renders overlap with zero idle waiting.

## Workspace Folder Convention (8 Folders)

Expect (and **automatically create if missing** at the start of Phase 1) these folders in the active workspace:
- `RAW FILES/` — Input raw videos (`.mp4` / `.mov`).
- `REF/` — Visual style reference image(s). **Keep strictly character-free** (environments, materials, lighting, rendering aesthetic only) — NEVER copy characters, outfits, props, or scene content from `REF/`.
- `CHARACTER_SHEETS/` — 16:9 4-view character turnaround sheets (e.g., `01_Deny_OrangeTee_Sheet.jpg`), optional Face/Bust Close-Up crops, and Outfit Variants used in **both** image restyling and Kling `omni_ref_video` (`image_4+`). When pivoting art direction (e.g., clay → plastic), archive existing sheets to `CHARACTER_SHEETS/_BACKUP_STYLE/` first and version iterations (`v1`, `v2`, `v3`).
- `CHARACTER_SCALE/` — Dedicated folder for side-by-side character height lineup sheets (e.g., `01_Main_Cast_Scale_Sheet.jpg`) to lock relative character heights and proportions on **2+ character shots**.
- `ASSET_SHEETS/` — Dedicated folder for recurring prop, foliage, texture, and sponsor product sheets (e.g., trees, boats, marine life, product bottles) so objects stay consistent across cuts.
- `LANDSCAPE_SHEETS/` — Dedicated folder for wide 16:9 **outdoor establishing landscape sheets** (sky gradients, horizon line, coastline, sun direction, coastal village/dock backdrops) to lock consistent outdoor atmosphere and lighting across every outdoor shot.
- `WORK/<video_stem>/` — Intermediate working directory per clip:
  - `proxy_<res>.mp4` — Clean matching-resolution H.264+AAC upload proxy (when needed; freeze-frame + silence padded to `3.04s` if original duration `< 3.00s`)
  - `candidates/` — 8 extracted candidate frames + `cand_sheet.jpg` (labeled 3×3 contact sheet)
  - `selected/` — `frame_1.jpg`..`frame_N.jpg` (3–9 verified sharp frames, with sharpest unobstructed face as `frame_1` anchor)
  - `styled/` — `styled_frame_1.jpg`..`styled_frame_N.jpg` (restyled frames)
- `OUTPT/` — Final watermark-free restyled videos, named identically to the source file (`OUTPT/<original_filename>`).

**Resume-safe:** Automatically skip any video in `RAW FILES/` that already has a completed non-empty file in `OUTPT/<original_filename>` (costs 0 credits).

---

## Default Model & Batch Settings (Unless User Overrides)

Verify live availability via `who_am_i(tools=["omni_ref_video", "image_to_video"])` once at the start of the run:
- **Primary V2V Tool & Model:** `omni_ref_video` with **`kling-video-v4_0`** (or **`kling-video-v4_0_flash`** if user requests faster/lower-credit Omni-Ref; both support optional **Kling Elements** `elements` + `<<<id>>>` binding).
- **First/Last Frame I2V Fallback:** `image_to_video` with **`kling-video-v4_5_preview`** (3–45s, `480p`/`1080p`) or `kling-video-v4_0` when a clip is blocked on video upload or user requests start/end frame generation.
- **Resolution:** `720p` default (supports `480p` fast test, `720p`, `1080p`, or `4K / Source`).
- **Aspect ratio:** `16:9` (or match source video aspect ratio).
- **Duration:** `round(source_duration_seconds)` clamped to `3`–`30` on Omni-Ref (flag and skip any clip >30s).
- **HDR:** `none` (720p does not support HDR).
- **Output count (`imageCount`):** `1`.
- **Multi-shot (`prefer_multi_shots`):** `true` (required single-value enum on `kling-video-v4_0`).
- **Audio & Lip-Sync:** `keepOriginalSound: "true"`, `enable_audio: "false"` (mutually exclusive — preserves original video audio), with **Lip-Sync Lock enabled by default**.
- **Wave / Batch Slicing:** For large episodes (e.g., 50–215 clips), honor user wave limits (`First 10`, `Next 25`, `All Pending`, or custom `N`) and report a **pre-run estimated credit cost** before submitting. Once authorized, execute the wave end-to-end without pausing between clips (unless the user explicitly requested **Review Styled First** gate mode).
- **Episode Priority Prompt (Master Directive):** Any global prompt note supplied by the user (e.g., *"smooth matte plastic 3D look"*, *"stop-motion animation"*, *"bright tropical daylight"*) is the **#1 highest-priority directive** for the entire episode (all waves/clips in that project) and **drives every downstream prompt** — Character Sheets, Asset Sheets, Landscape Sheets, Scale Sheets, Nano Banana frame restyles, and Kling video prompts (overriding default style wording like claymation, while still staying scoped to the current project without overwriting `SKILL.md`). Per-clip notes layer on top for clip-specific overrides.
- **Billing rule:** Kling 4.0 Omni-Ref is billed **per second**, and **input video duration is included in the total billed duration**.

### Dual-Provider Image Generator (Nano Banana ⇄ Higgsfield `nano_banana_3`)
- **Primary:** Use Antigravity's built-in **Nano Banana** (`image-generator` subagent) for frame restyling, character sheets, asset sheets, and scale sheets.
- **Automatic fallback:** If built-in Nano Banana fails due to **out of credits / quota exhausted / rate-limit block**, automatically switch to **Higgsfield AI** using **`nano_banana_3`** via CLI (on Windows PowerShell use `higgsfield.cmd` to avoid `.ps1` execution policy):
  ```powershell
  higgsfield.cmd generate create nano_banana_3 --prompt "<prompt>" --aspect_ratio 16:9 --image "<selected_frame>" --image "<char_sheet_or_ref1>" --image "<ref2>" --wait --json
  ```
  Download the returned result URL via `curl.exe -L -s -o`, visually inspect it with `read_file`, track **Higgsfield credits used** separately, and continue seamlessly. (If `higgsfield.cmd account status` shows not authenticated, prompt the user to run `higgsfield.cmd auth login`.)
- **Auto-return to Nano Banana:** At the start of each new wave (or when the user asks), re-test built-in **Nano Banana** first and automatically return to it as soon as its quota resets.

---

## High-Speed Pipelined Execution Workflow

### Phase 1 — Auto-Init, Live Credits, Smart Proxy Prep & Reference Pre-Upload
1. **Auto-initialize missing folders:** Ensure `RAW FILES/`, `REF/`, `CHARACTER_SHEETS/`, `CHARACTER_SCALE/`, `ASSET_SHEETS/`, `WORK/`, and `OUTPT/` exist in the active workspace. If `RAW FILES/` is empty, inform the user that all folders are ready and wait for input videos/references.
2. Ensure `imageio-ffmpeg` is available (`python -m pip install -q imageio-ffmpeg` if missing).
3. Read style reference image(s) in `REF/` and existing sheets in `CHARACTER_SHEETS/`, `CHARACTER_SCALE/`, and `ASSET_SHEETS/` via `read_file`. Record a short immutable **Character Bible** descriptor per character (age, height, hair, skin tone, outfit) in scratch JSON to inject verbatim into every prompt.
4. **Smart Match-Resolution Proxy & Contact-Sheet Prep:** Run **one parallel Python batch script (`ThreadPoolExecutor`)** across all pending videos in the active wave (excluding any already in `OUTPT/`) to:
   - Probe duration, resolution, codec, file size, fps, and audio stream.
   - **Smart Auto-Proxy Rule:** Generate a matching-resolution H.264+AAC proxy (`WORK/<stem>/proxy_<res>.mp4`, matching target output resolution — e.g. `1280×720` for `720p` or `1920×1080` for `1080p`) **ONLY when**:
     1. Source resolution > target resolution, OR
     2. Source duration `< 3.00s` (apply `tpad=stop_mode=clone:stop_duration=2` + `apad` + `-t 3.04` in the same pass), OR
     3. File is heavy (`> 25 MB`) or non-H.264/AAC (`.mov`, ProRes, HEVC, incompatible audio).
     - Otherwise **bypass proxy re-encoding** and upload the clean source `.mp4` directly!
     - **GPU acceleration:** Auto-probe `-hwaccel cuda` + `h264_nvenc`; fall back to `-hwaccel cuda` + `libx264 -preset veryfast -crf 20` (or CPU if CUDA unavailable).
   - Extract **9 evenly spaced candidate frames** (5%–95% of original duration) into `WORK/<stem>/candidates/` **AND** assemble one labeled **3×3 contact sheet** (`WORK/<stem>/candidates/cand_sheet.jpg`, `1920×1080` with frame numbers `1–8` and timestamps) per clip.
   - Record clip metadata (`filename`, `stem`, `orig_duration`, `kling_duration`, `needs_trim`, `upload_video_path`) and `start_time` in scratch JSON.
5. Call `who_am_i(tools=["omni_ref_video", "image_to_video"])`, `query_membership_and_credits()`, and (if Higgsfield is used) `higgsfield.cmd account status` once to record **starting Kling & Higgsfield credit balances** (preserving any cumulative **Pre-Batch-1** balance across waves in scratch JSON).
6. **Pre-upload reference sheets once:** Upload all existing sheets in `CHARACTER_SHEETS/`, `CHARACTER_SCALE/`, and `ASSET_SHEETS/` to Kling via `file_upload` + `curl.exe` and cache `{sheet_filename: kling_url}` in scratch JSON (or register recurring characters as **Kling Elements** via `element_create` if enabled).

### Phase 2 — Auto-Scan Cast/Assets/Scale & Contact-Sheet Frame Selection
1. **Auto-Scan Episode for Missing Cast, Assets & Scale:**
   - **New Characters (`CHARACTER_SHEETS/`):** If any clip introduces a character without a sheet in `CHARACTER_SHEETS/`, pick their sharpest unobstructed frame and auto-generate a matching **16:9 4-view turnaround sheet** (Front, Three-Quarter, Side Profile, Back + 3 expression busts, warm neutral studio backdrop, no text/watermarks), visually verify, save to `CHARACTER_SHEETS/<next_num>_<CharacterLabel>_Sheet.jpg`, add their locked **Character Bible** descriptor, and cache the Kling URL. For close-up heavy characters, optionally save a **Face/Bust Close-Up** crop.
   - **New Recurring Assets (`ASSET_SHEETS/`):** If clips introduce recurring environments, props, or sponsor products not yet in `ASSET_SHEETS/`, auto-generate matching style-locked asset sheets into `ASSET_SHEETS/` and cache their Kling URLs.
   - **Auto-Sync Height Lineup (`CHARACTER_SCALE/`):** Whenever new characters are added (or heights/ages are adjusted), automatically generate/update `CHARACTER_SCALE/01_Main_Cast_Scale_Sheet.jpg` showing all cast members side-by-side at true relative heights and update its cached Kling URL.
2. **Contact-Sheet Frame Selection** (for each pending video in the wave):
   - Inspect **`WORK/<stem>/candidates/cand_sheet.jpg`** via `read_file` (1 image read per clip).
   - **Smart frame count (minimum 3, max 9 frames per clip):**
     - **Default (`min 3`, configurable `3–9`):** pick at least **3 sharp, clear frames** (`frame_1..3.jpg`, up to **9** when requested — extracting a 3×3 contact sheet of 9 candidate frames) for every clip to lock character identity, pose continuity, and lighting.
     - **Dialogue / talking clips:** include at least **1 sharp neutral/closed-mouth frame** and **1 sharp mid-speech open-mouth frame** among the picked frames so Nano Banana and Kling render consistent mouth interior/teeth during speech.
   - **Identity-First Anchor Rule:** Place the **sharpest unobstructed front / three-quarter face frame as `frame_1`** (`image_1` in Kling), since Kling weights `image_1` strongest for face identity.
   - Always reject motion blur, mid-transition frames, black frames, or cut-off subjects.
   - Copy chosen frames to `WORK/<stem>/selected/frame_1..N.jpg`, tag appearing `CHARACTER_SHEETS/` characters, flag `use_scale = true` on **2+ character shots**, note any `ASSET_SHEETS/` or **previous-shot lighting continuity** (`match_prev_shot`), and note any source subtitles/TV logos to omit.

### Phase 3 — True Per-Clip Streaming (Image Restyle + Kling Overlapped!)
**CRITICAL EFFICIENCY RULE: Stream per clip — never wait for the slowest frame in a wave before submitting ready clips, and never wait for Kling renders before restyling frames for the next clips.** *(If the user explicitly enabled **Review Styled First** gate mode, pause between Nano Banana and Kling to let them approve styled frames before spending Kling credits.)*

Maintain **up to 4–5 Kling jobs rendering concurrently** while streaming image restyling in parallel:
1. **Launch Nano Banana (`image-generator`) subagents in parallel** (auto-falling back to Higgsfield `nano_banana_3` on quota limit):
   - **Reference image slots (max 3 images per Nano Banana call):**
     - **Single-character clip:** **(1)** `selected/frame_X.jpg`, **(2)** matching `CHARACTER_SHEETS/` sheet, **(3)** `REF/` style plate (or previous shot's approved `styled_frame_1.jpg` when `match_prev_shot` is enabled for scene continuity, or relevant `ASSET_SHEETS/` sheet).
     - **Multi-character clip (2+ characters):** **(1)** `selected/frame_X.jpg` + **(2–3)** primary matching `CHARACTER_SHEETS/` sheets (or 1 primary sheet + `CHARACTER_SCALE/` lineup sheet when relative heights are critical).
     - **Scenery-only clip:** `selected/frame_X.jpg` + `REF/` style plate + relevant `ASSET_SHEETS/` sheet.
   - Inject each appearing character's **Character Bible** descriptor verbatim; apply ONLY visual style from `REF/` (never copy content); preserve 100% of source composition, camera angle, framing, pose, and background; full-bleed aspect ratio, no black bars, no text/logos/watermarks.
2. **As soon as ANY single clip's styled frames finish:**
   - Visually verify styled frames and copy to `WORK/<stem>/styled/styled_frame_1..N.jpg` (strictly paired to that same clip).
   - Assign a fresh RFC 4122 UUIDv7 `taskTraceId`.
   - Upload `upload_video_path` (`video_1`) + `styled_frame_1..N.jpg` (`image_1..N`) in parallel via `file_upload` + `curl.exe` (never log tickets or signed URLs in chat).
   - **Blocked-Upload Recovery:** If Kling blocks a video upload (e.g., safety filter on shirtless characters), do **NOT** fail the whole batch — log the clip in the **Blocked / Failed Queue** and apply or offer recovery: **Option 1 (Auto-Clothe Styled Frame)** to add tasteful clothing in Nano Banana and retry, or **First/Last Frame I2V Fallback** (`kling-video-v4_5_preview` / `kling-video-v4_0`).
   - Bind inputs for `omni_ref_video`:
     - `video_1`: the clip's upload video URL
     - `image_1..N`: the clip's 1–3 styled frames (`image_1` = face anchor)
     - Next slots (`image_{N+1}`..`image_10`): **ONLY** cached Kling URLs for characters actually appearing in this clip + **`CHARACTER_SCALE/`** (on 2+ character clips) + relevant **`ASSET_SHEETS/`** (if needed). Never attach sheets of absent characters.
   - Submit `omni_ref_video` once with a **rich, video-descriptive restyle prompt**:
     - Explicitly bind `视频1`, `图片1..N`, and `图片{N+1}+` (including Character Bible descriptors and relative height lock from Scale Sheet if attached).
     - Describe shot type, camera movement, every character + wardrobe + starting position, start-to-end action/gesture/gaze progression, environment/lighting, plus any one-time user prompt note.
     - **Lip-sync & speaking fidelity:** Explicitly instruct Kling to **strictly match every speaking character's exact lip movement, mouth shapes, jaw opening, and facial expression timing from `视频1`** in sync with the preserved original dialogue audio (`keepOriginalSound: "true"`) — never freeze the mouth while talking, and keep mouths closed/natural when silent.
     - Explicitly omit any source subtitles/TV logos; no extra characters, no scene cuts, no text or watermarks.
   - Record `{video_name, generationId, taskTraceId, creditsConsumed, imgEngine, orig_duration, needs_trim, status}` in the batch tracker JSON inside `scratch/`.

### Phase 4 — Batch Polling, Downloading, Trimming & Verification
1. Poll all active `generationId`s together in parallel using `query_tasks` (use `schedule` 30–45s one-shot timers only when waiting on remaining renders; never shell `sleep`).
2. As each task reaches `COMPLETED`:
   - Download `urlWithoutWatermark` (fallback to `url` if absent) via `curl.exe -L -s -o`.
   - If `needs_trim` is true (original `< 3.00s`), save raw Kling output to `WORK/<stem>/kling_raw.mp4` and trim back to exact `orig_duration` into `OUTPT/<original_filename>` using the probed GPU/fast encoder (`-hwaccel cuda` + `h264_nvenc` if supported, else `libx264 -preset veryfast -crf 18`, `-pix_fmt yuv420p -c:a aac`). Otherwise save directly to `OUTPT/<original_filename>`.
   - Verify non-zero file size, expected resolution, duration, and audio stream via `ffmpeg`.
3. If any task fails or is blocked, log the exact sanitized error, `generationId`, and recovery option — **never auto-retry a paid Kling submission** without reporting it.

### Phase 5 — Detailed Multi-Wave Report, Total Time & Dual-Provider Credit Summary
1. Call `query_membership_and_credits()` (and check Higgsfield credits if used) after all tasks finish and record **`end_time`**.
2. Present a comprehensive summary:
   - **Per-Clip Ledger Table:** output link (`OUTPT/<filename>`), status (`Completed` / `Skipped (Resume)` / `Blocked` / `Failed`), `Src → Billed Sec` (`pad+trim` badge), styled frames + image engine (`Nano Banana` vs `Higgsfield nb3`), attached cast/scale refs, `generationId`, render time, and `creditsConsumed`.
   - **Cumulative Time & Dual-Provider Credit Summary:**
     - **Total time to finish:** exact elapsed wall-clock duration (`Xm Ys` / `Xh Ym Zs`, plus average time per clip).
     - **Kling Credits:** Pre-Batch-1 starting balance (when multi-wave), wave start balance, ending balance, wave credits used, and cumulative episode credits used (plus avg cr/clip and avg cr/billed sec).
     - **Higgsfield Credits:** starting balance, ending balance, and total Higgsfield fallback credits used (if applicable).
   - List any **Blocked / Failed** clips clearly with 1-click recovery options (`Option 1: Auto-Clothe` or `I2V Fallback`), and offer **CSV / PDF report export** when requested.

   - **Zero Double-Billing Resume Rule:** Immediately persist every submitted `{clip, generationId, taskTraceId, status: "SUBMITTED"}` to `WORK/_taijutsu_state.json` (atomic write). On any resume or after `/compact`, **always poll and download existing `SUBMITTED` `generationId`s first** before ever submitting a new paid Kling job!
   - **Pre-upload TTL & Kling Elements:** Cache `{filename: {url, uploaded_at}}` with a **4-hour TTL** (auto-re-upload expired signed URLs on Day 2 waves, or register recurring cast as permanent **Kling Elements** via `element_create`).
   - **Auto-Detect `> 30s` / Hard Cuts:** In Phase 1 Proxy Prep, flag clips `> 30s` or containing internal hard scene cuts (`scdet`) and split into clean `< 25s` single-shot segments before restyling.
   - **Nano Banana 3-Image Cap Composite:** On crowded shots (`3+` characters + Scale Sheet + Asset Sheet), stitch appearing cast sheets + Scale Sheet into 1 clean PIL composite reference board so Nano Banana gets `[source_frame, composite_cast_board, asset_or_ref]`, while Kling (`10`-image hard cap) receives each individual sheet cleanly (warn if `pickedFrames + cast + scale + assets > 10`).
   - **Timeline-Exact FPS & Audio Remux:** In Phase 4, conform output FPS/duration to the exact source clip (and remux original source audio when needed) so stitched episodes maintain frame-accurate lip-sync on Premiere/AE timelines.

---

## Using with `/swarm` (Recommended for Large Batches of 10–215+ Clips)

For large episodes, the user can invoke `/swarm` (e.g., `/swarm run /taijutsu with 3 workers`, `First 10` or `Next 25`):
- **Workers (2–5 parallel workers):** Own parallel inspection of `cand_sheet.jpg` for their assigned slice, select 3–9 sharp frames into `WORK/<stem>/selected/frame_1..N.jpg` (putting the clearest face as `frame_1` anchor and including closed+open mouth frames for dialogue), save per-clip tags/notes into **`WORK/<stem>/clip_meta.json`** (one file per clip so parallel workers never collide on a shared JSON file), tag appearing `CHARACTER_SHEETS/` characters + `use_scale` on 2+ character shots + `talking` flag + `ASSET_SHEETS/` / `LANDSCAPE_SHEETS/` + any **new unlisted character or recurring asset** with its sharpest frame path, note subtitle/logo overlays to omit, and post concise scene descriptions back to `@coordinator`. *(Swarm workers do not have `image-generator` or Kling MCP tools directly.)*
- **Coordinator:** Runs Phase 1 upfront (auto-creates all 7 folders, smart match-resolution proxy + contact-sheet generation, checks starting Kling + Higgsfield credits & `start_time`, pre-uploads `CHARACTER_SHEETS/`, `CHARACTER_SCALE/`, `ASSET_SHEETS/`), spawns workers on sharded video slices, auto-generates any missing cast/asset sheets and auto-syncs `CHARACTER_SCALE/`, streams **Nano Banana** (with Higgsfield fallback + auto-return) overlapped with **4–5 concurrent Kling Omni-Ref** jobs, isolates any blocked uploads for recovery, downloads/trims watermark-free MP4s to `OUTPT/`, verifies all outputs, and reports the final **cumulative multi-wave time + Kling & Higgsfield credit report**.
