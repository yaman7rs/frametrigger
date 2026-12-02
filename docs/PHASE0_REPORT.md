# FrameTrigger: Phase 0 Inspection Report (v0.2 → v0.3)

*Supported by Yeezko*

Inspected: the v0.2 project at commit `47b2001` (branch `main`, local only, not yet on GitHub).
**No project files were changed during this inspection.** All line numbers refer to `ult_trigger.py`.

---

## Summary

- **What v0.2 is:** one 1,426-line Python file plus build scripts. Its timing engine performs well in synthetic tests but has **never run on Windows or against the real game**.
- **Top 5 risks:**
  1. There is no real-game footage yet.
  2. All Windows-specific code is unexecuted.
  3. Import performs no size or structure validation.
  4. If the marker is hidden for a quarter of a second, the countdown is cancelled.
  5. The tests live outside the repository.
- **Recommended approach:** keep the algorithms exactly as they are, and move them behind a "frame source" boundary so they can be tested without a screen and run on recorded clips. Then build the library, file format and new UI on top.
- **Five decisions are needed before Phase 1** (listed at the end).

---

## A. Complete codebase analysis

### A.1 Project structure

| File | Lines | Purpose |
|---|---|---|
| `ult_trigger.py` | 1426 | Entire application: engine, Windows input/output, settings, UI |
| `README.md` | 62 | User guide (stun bar setup, Windows warning, sharing) |
| `requirements.txt` | 4 | `mss==10.2.0`, `numpy==2.5.5`, `pillow==13.0.0`, `opencv-python-headless==5.1.0.95` |
| `build_exe.bat` | 16 | Local Windows build (pip install + PyInstaller one-file) |
| `.github/workflows/build.yml` | 33 | GitHub Actions Windows build + release upload (never run) |
| `.gitignore` | 4 | build/dist/spec/pycache |

**Tests are not in the repository.** Unit and end-to-end tests exist only in the developer's temporary cloud workspace (see C.3). They must be moved into `tests/`.

### A.2 Entry point
`main()` (line 1421) → `App()` (Tkinter root, line 816) → `mainloop()`.
On import, the module sets per-monitor DPI awareness and a 1 ms Windows timer resolution (lines 43–58).

### A.3 Module map (sections of the single file)

| Lines | Section | Key items |
|---|---|---|
| 1–75 | Header, imports, constants | Tracking constants (`FIT_WINDOW_S=0.6`, `LOST_AFTER_S=0.25`, `MAX_CHECKS_PER_SEC=240`, …) |
| 77–215 | Keys and Windows input | Key tables, `SendInput` structures, `send_press`, `key_is_down`, admin helpers, `beep` |
| 217–247 | Timing primitives | `AnyOf`, `wait_until` (re-reads a moving target), `precise_sleep_until` |
| 250–308 | Screen and image helpers | `primary_monitor`, `grab_all_screens`, base64 image encode/decode, `fit_to_screen` rescaling |
| 310–347 | Cue matching | `Matcher` (normalised correlation "Shape", mean-difference "Color", combined) |
| 349–395 | Stun bar maths | `subpixel_peak`, `MarkerFinder` (OpenCV template match), `fit_line` (least squares) |
| 398–428 | Actions | `run_action`: Assist countdown (beeps + flash) or Auto key press |
| 430–485 | Capture loop | `WatcherBase` thread, paced to 240 checks/s, black-screen warning |
| 487–517 | Cue engine | `CueWatcher` (streak confirmation, delay, cooldown, wait-until-gone) |
| 519–627 | Stun bar engine | `BarWatcher`: state machine (wait → armed → done), prediction, live refinement, accuracy log, practice feedback |
| 629–718 | Settings | `DEFAULTS`, `PROFILE_KEYS`, `LIMITS`, `CHOICES`, `clean_config`, load/save |
| 722–813 | Region picker | Full-screen frozen screenshot; multi-step boxes/clicks |
| 816–1418 | Main window | Layout, live preview, profiles, start/stop, flash overlay, hotkeys, timers |

### A.4 Dependencies
- **Third-party:** mss (screen capture), numpy, Pillow (images, PNG, Tk images), OpenCV headless (template matching, colour conversion).
- **Standard library:** tkinter/ttk, ctypes (Win32), winsound, threading, queue, json, base64, collections.deque.
- **Build:** PyInstaller 6.22.3, Python 3.12 (in CI).

### A.5 Threading and performance-sensitive operations (verified)
- **Tk main thread:** all UI work, plus four timers:
  - hotkey polling every 20 ms (`_tick_hotkeys`),
  - the event queue every 10 ms (`_tick_events`),
  - the preview every 100 ms (`_tick_preview`, converts a frame to a picture),
  - debounced settings save after 400 ms.
- **Watcher thread (daemon):** the capture-and-analysis loop at up to 240 Hz (`WatcherBase._loop`, line 467). It grabs a region with mss, then runs `Matcher` or `MarkerFinder` + `fit_line`.
- **Action thread (daemon, one per trigger in stun bar mode):** `run_action` with a **live target** (`lambda: self.target_t`), which the watcher keeps refining until the moment (line 585).
- **Cue mode** runs the countdown **inside** the watcher thread, so capture pauses during the countdown. That's intended.
- **Shared state without locks:** the settings dict `cfg` is shared by reference between UI and engine (line 435) so tweaks apply live. The UI reads `watcher.latest`, and the action thread reads `target_t`. This is safe today only because CPython assigns attributes atomically. It becomes fragile once UI and engine are separated.

### A.6 Screen capture (verified)
- mss (GDI BitBlt on Windows). Each watcher grabs only its own region.
- Coordinates are stored **relative to the primary monitor's top-left, in physical pixels**. The process is per-monitor DPI-aware, so Tk geometry and mss agree.
- The setup picker freezes all monitors, so negative coordinates (monitor on the left) are handled in code. Untested.

### A.7 Settings storage (verified)
- `%APPDATA%\UltTrigger\settings.json`: one flat dict holding **app preferences and the single active setup**, including base64 PNG images.
- Written atomically (temp file + `os.replace`), debounced 400 ms after each change.

### A.8 PyInstaller configuration
- No `.spec` file. Command line: `--noconfirm --onefile --windowed --name UltTrigger ult_trigger.py` (in both `build_exe.bat` and CI).
- No icon and no version resource. **Never built on Windows yet.** OpenCV 5.1 + PyInstaller one-file is unverified.

### A.9 Technical weaknesses (verified in code)

| ID | Weakness | Where | Impact |
|---|---|---|---|
| W1 | Engine, Windows input/output and UI are in one file; the capture loop is hard-wired to mss | 467–481 | The engine can't be tested without a screen, and can't analyse recorded clips |
| W2 | One setup at a time; preferences and setup mixed in one file | 629–718 | Blocks the setup library |
| W3 | Live settings dict shared across threads without locks | 435, 543 | Fragile after refactoring |
| W4 | `fit_line` has no outlier rejection; one false detection raises the error check and pauses prediction for up to 0.6 s | 378–395, 560 | A countdown could start late (fewer beeps) |
| W5 | Marker unseen for more than 0.25 s while armed **cancels** the countdown | 568–574 | Effects covering the swirl just before the moment could cancel a valid trigger |
| W6 | Re-arming requires the marker to disappear | 568–574 | If the stun bar stays visible between stuns, the second stun won't trigger (unknown until real footage) |
| W7 | Marker search is single-scale and greyscale | 359–375 | HUD glow/animation or a scale change lowers the match score |
| W8 | Countdown sound via blocking `winsound.Beep`; real audio delay unmeasured | 208–214 | Assist accuracy depends on audio delay (Bluetooth headsets can add 100–300 ms) |
| W9 | Window is about 860 px tall and not resizable | 914–1047 | May not fit 1366×768 laptop screens |
| W10 | UI errors show only the message; no traceback is logged | 855–857 | Hard to debug user reports |

### A.10 Existing bugs (verified by reading the code)

| ID | Bug | Where |
|---|---|---|
| BUG-1 | Import checks only numeric/choice keys. `region`, `bar_track`, `screen` and image fields pass unchecked, so a malformed profile can crash on Start. A profile with `screen: [0, 0]` raises `ZeroDivisionError` in `same_shape`. | 684–698, 274, 1233–1245 |
| BUG-2 | No limit on profile file size or image dimensions (Pillow only warns at its default limit) | 1225–1226, 270–271 |
| BUG-3 | Importing a v0.1 cue profile (no `watch` key) leaves the app in Stun bar mode, so the imported cue is hidden | 1233–1249 |
| BUG-4 | The ult-spot spinbox allows ±10,000 while validation allows ±100,000 (cosmetic) | 960 vs 670 |

No defects were found in the timing maths; see the synthetic test results in C.3.

### A.11 Compatibility risks
- **Windows code paths are unexecuted:** 31 Windows-specific references (DPI awareness, SendInput, GetAsyncKeyState, winsound, flash-window styles, admin relaunch) have never run on Windows.
- **Capture:** exclusive fullscreen may return black (a warning exists). HDR displays may shift colours. Multi-monitor setups and Windows scaling at 125%, 150% and 175% are untested.
- **Real game:** no footage analysed yet. A tester reports a 2–3 frame window and a random 2–6 frame delay inside the game. That delay caps the success rate, and no app can remove it.

---

## B. Current architecture diagram

```
┌──────────────────────────── App (Tk main thread) ─────────────────────────────┐
│ Widgets ⇄ cfg dict ⇄ %APPDATA%\UltTrigger\settings.json (prefs + 1 setup)     │
│ RegionPicker overlay ──► setup data ──► cfg                                   │
│ Timers: hotkeys 20 ms (F8 start/stop, F9 setup) │ events 10 ms │ preview 100 ms│
│ Flash overlay (invisible window, alpha toggled)                               │
└───────────────┬───────────────────────────────▲───────────────────────────────┘
        start/stop│                                │ queue: log / flash / stopped
                  ▼                                │ + watcher.latest (preview)
┌──────── WatcherBase thread: mss.grab(region) up to 240×/s ─────────────────────┐
│  CueWatcher: Matcher score ─► streak ─► run_action (blocking)                  │
│  BarWatcher: MarkerFinder ─► history ─► fit_line ─► ETA ─► state machine       │
│               wait ──(ETA ≤ lead+0.3 s)──► armed ──(action done)──► done       │
│                 ▲────────────── marker gone > 0.25 s ───────────────┘          │
└───────────────────────────────┬────────────────────────────────────────────────┘
                                │ target_t refined every check
                    ┌───────────▼────────────┐
                    │ Action thread          │  Assist: beeps + flash
                    │ run_action(live target)│  Auto: SendInput (to be removed)
                    └────────────────────────┘
```

---

## C. Existing functionality inventory

### C.1 Features

| Feature | Status | v0.3 plan |
|---|---|---|
| Stun bar setup (3 steps on a frozen screenshot) | Works in synthetic test | Becomes wizard steps 3–4 |
| Stun bar tracking + prediction + live refinement | Works in synthetic test | **Keep algorithm unchanged** |
| Accuracy log ("last beep was +N ms off") | Works in synthetic test | Feeds the Timing Assistant results |
| Practice feedback ("you pressed R N ms late") | Code only (Windows) | Keep (reads key state only) |
| Cue mode (match, streak, delay, cooldown, wait-until-gone) | Works in synthetic test | Keep |
| Assist countdown (1–5 beeps, gap) + ULT NOW flash | Synthetic test (beep recorded, not heard) | Keep; move to an asynchronous sound service |
| **Auto key press (SendInput)** | Code only | **Remove** (decision 2) |
| **Restart as admin** | Code only | **Remove** (only needed for Auto) |
| Test countdown in 3 s | Works | Becomes Test mode |
| Configurable hotkeys (F8/F9 default) | Code only (Windows) | Keep defaults |
| Setup from screenshot file (+ rescaling) | Works | Keep in the wizard |
| Export/import `.ultprofile` (JSON) + rescaling | Works; validation gaps | Replaced by the new format; old files still importable |
| Keep window on top, log panel, black-screen warning | Works | Keep |

### C.2 Settings currently exposed
Watch mode, Assist/Auto, ult key, hold time, beeps, gap, flash, cooldown, hotkeys, keep-on-top. Cue: delay, threshold, match method, confirm checks, wait-until-gone. Stun bar: ult spot x, shift (ms), marker threshold.

### C.3 Test evidence (temporary workspace, not in repo)

| Test | Result |
|---|---|
| Unit: Windows input layout (40 bytes), sub-pixel peak, line fit (−299.9 vs −300 px/s), marker finder (exact pixel on noise; 0.11 score when absent), rescaling, settings cleaning | Pass |
| End-to-end cue mode, 200 ms delay, 6 cues | 6/6 fired, +1.6 to +3.5 ms |
| End-to-end stun bar, marker at 280 px/s updated at ~60 fps, 6 stuns, 3-beep countdown | 6/6 fired; last beep +8.3 ms mean (constant half-frame display lag), **0.6 ms spread** |

---

## D. Profile format analysis

### D.1 `settings.json` (v0.1 and v0.2)
A flat dict combining:
- **Preferences:** `mode`, `key`, `hold_ms`, `beeps`, `beep_gap_ms`, `flash`, `cooldown_ms`, `toggle_hotkey`, `snapshot_hotkey`, `keep_on_top`
- **The single setup:**
  - shared: `watch`, `screen`, `profile_note`
  - Cue: `region`, `reference`, `delay_ms`, `threshold`, `match_mode`, `confirm_frames`, `wait_disappear`
  - Stun bar: `bar_marker`, `bar_track`, `bar_track_img`, `bar_target_x`, `bar_offset_ms`, `bar_min_score`

v0.1 files lack `watch` and all `bar_*` keys.

### D.2 `.ultprofile`
- **v0.1:** `{"app":"UltTrigger","format":1}` + cue keys + `beeps`, `beep_gap_ms`, `cooldown_ms`, `profile_note`, `screen`
- **v0.2:** `{"app":"UltTrigger","format":2}` + all of `PROFILE_KEYS` (cue and stun bar fields together, unused ones null)
- **Personal preferences are not exported** (key, hotkeys, mode, hold time, flash). That's correct and should stay that way.

### D.3 Semantics that must be preserved exactly
- **Rectangles:** `[x, y, w, h]` in physical pixels, relative to the primary monitor's top-left. `bar_track` always fully contains the marker image.
- **`bar_target_x`:** the x position (same coordinate system) where the marker's **centre** should be at the ult moment.
- **`bar_offset_ms`:** added to the predicted moment (negative = earlier). **`delay_ms`:** measured from the first matching check.
- **Images:** RGB PNG, base64. The marker is matched in greyscale.
- **`screen` and rescaling:** `screen` = primary monitor size at setup time. Rescaling is allowed only for the same aspect ratio (within 1%).

### D.4 Shortcomings
No ID, name, category, timestamps, or source/version info. Images are inline base64 (about 33% larger), with no checksum. Only one setup can exist.

---

## E. Version 0.2 compatibility and migration plan

1. **First start of FrameTrigger:** if `%APPDATA%\UltTrigger\settings.json` exists, open it **read-only** (never delete or modify it).
   - Create up to two library setups, "Stun bar (from Ult Trigger 0.2)" and "Cue (from Ult Trigger 0.2)", for whichever modes are configured. Make the one matching `watch` (default Bar) active.
   - Copy the preferences that still exist: hotkeys, beeps, gap, flash, cooldown, ult key (now used only for practice feedback). Drop the Auto mode preferences and force Assist.
2. **Importer:** reads `.ultprofile` format 1 and 2 **permanently**, plus the new archive format. Everything is converted to the v3 schema on import. A missing `watch` is inferred from which fields are present (fixes BUG-3).
3. **Field mapping (v0.2 → v3):**
   - `watch` → `detection.mode`
   - `bar_track` → `detection.bar.track`
   - `bar_target_x` → `detection.bar.target_x`
   - `bar_offset_ms` → `timing.shift_ms`
   - `bar_min_score` → `detection.bar.min_score`
   - `region` → `detection.cue.region`
   - `delay_ms` → `timing.cue_delay_ms`
   - images → separate PNG files
   - `screen` → `compatibility.screen` (+ aspect ratio)
   - `profile_note` → `description`
4. **Behaviour is identical by construction:** no coordinate, threshold or offset meanings change. A regression test runs the same synthetic scenario with the v0.2 settings and with the migrated setup, and requires identical trigger times (±0.5 ms).
5. **Export writes only the new format.** There is no down-conversion to `.ultprofile`.

---

## F. Proposed version 0.3 architecture

```
frametrigger/
  app.py                  entry point, logging, crash handler (traceback to local log)
  core/                   NO UI imports; algorithm code moved unchanged
    frames.py             FrameSource: ScreenSource (mss) | VideoSource (clip) | SyntheticSource (tests)
    timing.py             wait_until, precise_sleep_until, AnyOf
    cue.py                Matcher, cue state machine
    bar.py                MarkerFinder, subpixel_peak, fit_line, bar state machine
    engine.py             Engine thread: setup snapshot + FrameSource → typed state events
    assist.py             countdown scheduler (live target)
  profiles/
    schema.py             Setup v3 dataclasses + strict validation
    store.py              library folders, atomic writes, active setup
    archive.py            new-format zip import/export with limits
    legacy.py             .ultprofile v1/v2 + UltTrigger settings migration
    backups.py            10 revisions per setup, restore
    scaling.py            fit_to_screen (moved unchanged)
  official/
    bundled/              setups shipped with the app
    catalog.py            fetch, cache, compare versions
    verify.py             Ed25519 signature + sha256 per file
  services/
    settings.py           app preferences only (separate file)
    sound.py              pre-generated sounds, played without blocking
    hotkeys.py            GetAsyncKeyState polling (moved unchanged)
    paths.py              %APPDATA%\FrameTrigger, legacy path
  ui/  theme.py, components/, views/ (dashboard, assistant, my_setups, official, settings, help), wizard/, picker.py, flash.py
  resources/  icons, sounds
tests/  unit, engine regression, security, migration, UI smoke
tools/  sign_catalog.py (developer only, never shipped)
```

**Key decisions:**
- **FrameSource boundary:** this is the demonstrated technical reason to touch the engine (W1). The algorithms move **verbatim**. Only the source of frames becomes swappable, which enables screen-free tests on Windows CI and analysing your recordings with the same code.
- **Engine reads an immutable setup snapshot.** Live tweaks (shift, threshold) go through a thread-safe update method, which fixes W3.
- **Typed engine states** mapped from today's internals:
  - wait + marker unseen → **Searching**
  - wait + seen → **Tracking**
  - armed → **Trigger approaching**, then **ULT NOW**
  - done → **Completed**
  - unseen while armed → **Detection lost**
  - no setup → **Not configured**; exception → **Error**
- **Library on disk:** `setups/<uuid>/{setup.json, marker.png, track.png, preview.png}`, `backups/<uuid>/` (10 newest), `official/` (installed official setups, never mixed with personal ones), `settings.json` (preferences only).
- **Removed:** SendInput and mouse input code, Auto mode, hold time, admin relaunch.
- **Added dependencies (pinned):** `customtkinter` and `cryptography` (catalog signature check).

---

## G. UI redesign implementation plan

- **Toolkit:** CustomTkinter on top of the existing Tk, so the existing picker, preview and timers carry over.
  - **Risk:** CustomTkinter applies its own DPI scaling. The picker overlay must stay in physical pixels to match screen capture. Plan: keep the picker a plain Tk window, and test at 100/125/150/175% scaling on 1 and 2 monitors.
  - PyInstaller needs CustomTkinter's data files (`--collect-data customtkinter`).
- **Shell:** sidebar navigation (Dashboard, Timing Assistant, My Setups, Official Setups, Settings, Help) using the given palette. Dark default. "Supported by Yeezko" on the About page and splash.
- **Reusable components:** Card, StatusPill (one colour per engine state), PrimaryButton, SecondaryButton, SetupTile, Stepper (wizard), Toast, EmptyState, Tooltip, SectionHeader.
- **Timing Assistant:** large state display (Searching → Tracking → Approaching with countdown → ULT NOW → result), live bar preview (red spot, green marker), "last beep ±N ms", "your press ±N ms". The engine runs on its own thread; the UI polls events about 30 times/s and redraws the preview at most 10 times/s.
- **Wizard (5 steps):** the existing picker becomes steps 3–4 (marker box, bar path, click the spot). Step 5 runs a live detection test: marker found, speed, ETA.
- **New, recommended: "Find my timing" calibration.** The app plays steady beeps, the player taps R on each beat, and the app measures the average offset (audio delay + habit) and fills in **Shift** automatically. This addresses W8.
- **Settings, Simple** (default): sound on/off and volume, countdown beeps and gap, flash, hotkeys, appearance, screen. **Advanced:** marker threshold, cue match options, confirm checks, shift, cooldown, debug/performance view.
- **Window:** resizable with a minimum of about 1000×640, so it fits 1366×768 (fixes W9).

---

## H. Security and testing plan

### H.1 Import security (new archive format)
- **Size limits:** archive ≤ 5 MB, total uncompressed ≤ 20 MB, ≤ 8 entries, compression ratio ≤ 100×.
- **Allowed names only:** `manifest.json`, `setup.json`, `marker.png`, `track.png`, `preview.png`. No directories, `..`, absolute paths, backslashes or symlinks; anything else is rejected.
- **JSON:** ≤ 256 KB, strict schema (types, required fields, enums), all numbers range-checked, all rectangles inside the declared screen, screen size 640–7680 px. This fixes BUG-1.
- **Images:** PNG only, verified with Pillow; marker ≤ 512×512, track ≤ 3840×400, preview ≤ 1920×1080; global pixel limit set. This fixes BUG-2.
- **On import:** a new local ID is always generated (no overwrite, no ID collisions) and the original ID is kept as source info. Preview + confirm before saving. Atomic writes. Nothing is ever executed.

### H.2 Official catalog security
- `catalog.json` + detached Ed25519 signature on static HTTPS. The public key is embedded in the app; the private key stays offline on the developer's PC (`tools/sign_catalog.py`).
- Each entry lists a version and the sha256 of its file. The app caches the last valid catalog and keeps working offline. Official updates never touch personal copies.

### H.3 Privacy
- No accounts, no telemetry, no uploads.
- The only network request is the catalog check. It reveals the user's IP address to the host, so the privacy notice must say so, and it should be possible to turn it off (EU/German requirement).
- Local history deletion and backup management are included.

### H.4 Tests (pytest, in the repo)
- **Unit:** existing tests ported (line fit, sub-pixel, marker finder, cue matcher, rescaling, validation).
- **Engine regression with SyntheticSource:**
  - marker speeds 100–1500 px/s at 30/60/120/144 fps, with frame-time jitter, brief occlusions and false detections
  - pass criteria: no missed triggers, spread ≤ 2 ms, stable bias; v0.2 vs v0.3 trigger times identical ±0.5 ms
- **Real-clip regression:** your recordings become fixtures (VideoSource) once available.
- **Security:** zip slip, zip bombs, oversized/huge-dimension images, bad JSON, wrong types, out-of-range values, duplicate IDs, truncated files.
- **Migration:** fixture files for v0.1/v0.2 settings and `.ultprofile` v1/v2.
- **Windows CI** (GitHub Actions `windows-latest`): pytest, then build the exe, then a launch smoke test.
- **Manual Windows checklist:** DPI scales, multi-monitor, borderless vs fullscreen, audio delay (wired vs Bluetooth), SmartScreen/antivirus, CPU and memory while tracking.

---

## I. Ordered development milestones

| # | Milestone | Depends on | Exit criteria |
|---|---|---|---|
| M1 | Tests into repo; engine moved behind FrameSource (algorithms verbatim) | none | v0.2 regression results reproduced; tests run without a screen |
| M2 | Rename to FrameTrigger; remove Auto mode; split preferences from setup; new folder + legacy read | M1 | App runs; migrated settings identical |
| M3 | Setup schema v3, library store, validation, backups, v0.2 migration | M2 | Migration and validation tests pass |
| M4 | New archive import/export with security limits; `.ultprofile` import | M3 | Security tests pass |
| M5 | CustomTkinter shell: Dashboard, Timing Assistant, My Setups, Settings | M3 (M4 for import buttons) | UI never blocks the engine (measured); DPI matrix OK |
| M6 | Wizard, onboarding, test mode, "Find my timing", help, tooltips | M5 | First-time user completes setup without coordinates |
| M7 | Official setups: bundled first, then signed online catalog | M4 + hosting decision | Signature/offline/update tests pass; personal copies untouched |
| M8 | Release hardening: Windows CI, packaging, icon/version info, docs, privacy notice | all | Clean Windows install/uninstall, checklist passed |
| R | **Real-game calibration** from your recording (parallel track) | M1 | Exact spot + shift measured; needed before publishing an official Gowther setup |

---

## J. Potential breaking changes and prevention

| # | Change | Risk | Prevention |
|---|---|---|---|
| 1 | Name and folder `UltTrigger` → `FrameTrigger` | Settings "lost" | One-time read of the legacy folder; never delete it |
| 2 | `.ultprofile` (JSON) → new archive format | Old shared files unusable | Importer reads v1/v2 permanently |
| 3 | Auto mode removed | Existing Auto users surprised | Release note; migration switches to Assist explicitly |
| 4 | One setup → library | Active setup missing | Migrated setup is set active automatically |
| 5 | UI toolkit + DPI handling | Picker and capture misaligned | Picker stays plain Tk in physical pixels; DPI test matrix |
| 6 | Engine moved into modules | Timing drift | Regression suite must reproduce v0.2 trigger times before merge |
| 7 | Hotkeys | Muscle memory | Keep F8/F9 defaults and key names |
| 8 | New dependencies | Build breaks | Pinned versions; CustomTkinter data collected by PyInstaller; CI build on every change |
| 9 | Windows 10 vs 11 look | Visual differences | No Windows-11-only effects (e.g. Mica); test both |

---

## Decisions needed before Phase 1

1. **Approve this report** and start **M1**.
2. **Auto mode:** delete the code entirely (recommended: anything shipped can be re-enabled by tinkering; git history keeps it), or keep it in a private developer build?
3. **File extension:** the plan says `.utmacro`, but the app is now FrameTrigger and Assist presses nothing, so it isn't really a macro. Recommendation: **`.ftsetup`**.
4. **"Official Setups" wording:** "official" could suggest Netmarble endorsement. Recommendation: **"FrameTrigger Setups"** (or "Verified Setups") plus a line "Not affiliated with Netmarble".
5. **Catalog hosting:** GitHub Pages/Releases (free, static HTTPS; needs the GitHub account that's still pending), or another static host?
