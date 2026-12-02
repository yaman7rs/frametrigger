# FrameTrigger: developer guide

## Layout

| Package | What it does |
|---|---|
| `frametrigger/core/` | Detection and timing. **Trackers are pure calculators:** `update(t, frame) -> Update`. They contain no sleeping, sound or clock reads, so they run the same on the screen, on recordings and in tests. |
| `core/ring.py` | Stun ring: ring auto-detection (`detect_ring`), per-frame edge reading (`RingReader`), robust whole-round speed fit and moment prediction, extension judging (`RingTracker`). |
| `core/bar.py`, `core/cue.py` | Stun bar and cue modes (same maths as Ult Trigger 0.2). |
| `core/engine.py` | Real-time thread: screen → tracker → `Countdown` (assist beeps), practice key timing, attempt records. |
| `profiles/` | Setup model v3, validation, library store, `.ftsetup` archives (with security limits), backups, Ult Trigger 0.1/0.2 import and migration. |
| `official/` | Official setups: bundled files plus an Ed25519-signed online catalog. |
| `services/` | Paths (`FRAMETRIGGER_HOME` overrides), app settings, attempt log. |
| `ui/` | CustomTkinter interface. The region picker stays plain Tk so it uses real pixels. |

## Facts measured from the real game (Akumu, 1080p clip)

- The stun ring has 5 segments and empties clockwise from 12 o'clock at about 24°/s
  (15 s total, 3 s per segment).
- It keeps running during Gowther's ult cutscene, which lasts 1.90 s.
- The ring sits at (1232, 95, 100×100) on a 1920×1080 screen.

The regression fixture is `tests/fixtures/akumu_ring_clip.npz`.

## Tests

```
python -m pytest -q                       # everything (no display needed)
FRAMETRIGGER_TEST_VIDEO=clip.mp4 python -m pytest -q tests/test_core_ring_realclip.py
python tools/simgame.py --attempts 18     # simulated fight end to end (needs a display)
```

The simulated fight runs the real app against a fake boss whose ring follows the measured rules.
It adds the game's random 2–6 frame input delay and a hypothetical extension rule (the ult must
land in the last 2.5 frames). It reports the hit rate, the beep accuracy and whether the app
judged each extension correctly.

## Building

Run `build_exe.bat` on Windows, or `python -m PyInstaller --noconfirm FrameTrigger.spec`.
CI (`.github/workflows/build.yml`) runs the tests on Windows and builds the `.exe`. Pushing a
`v*` tag publishes the `.exe` on the Releases page.

## Publishing official setups

1. **Create a signing key (once):** run `python tools/sign_catalog.py keygen <path outside the repo>`.
   Put the printed public key into `frametrigger/official/keys.py`.
   **Never commit the private key.**
2. **Export the setup:** export a `.ftsetup` and upload it to static HTTPS hosting
   (e.g. GitHub Pages).
3. **Write the catalog entry:** run `python tools/sign_catalog.py entry <file.ftsetup> <url> <version>`
   and add the output to `catalog.json`.
4. **Sign the catalog:** run `python tools/sign_catalog.py sign catalog.json <private key>`, then
   upload `catalog.json` and `catalog.json.sig` without changing line endings.
5. **Ship it with the app (optional):** put the `.ftsetup` files in `frametrigger/official/bundled/`
   so they come bundled with the app.

## Releases and app updates

1. **Publish a release:** push a tag like `v0.3.1`. The Windows build then stamps that version and the
   update address into the app, builds `FrameTrigger.exe`, writes `update.json` (version, download
   address, size, SHA-256) and publishes them on the Releases page.
2. **How the app updates itself:** in **Settings → App updates**, the app reads
   `releases/latest/download/update.json`. It downloads the new exe from GitHub only (HTTPS, redirects
   checked), verifies the exact size and SHA-256, renames the running exe to `FrameTrigger.old.exe`,
   puts the new one in place and restarts. The old file is removed on the next start.
3. **Optional signing:** create a key with `tools/sign_catalog.py keygen`, put the public key in
   `frametrigger/official/keys.py`, and store the private key (PEM text) as the repository secret
   `FT_SIGNING_KEY`. Releases are then signed (`update.json.sig`). Once a public key is in the app,
   it refuses unsigned updates.
