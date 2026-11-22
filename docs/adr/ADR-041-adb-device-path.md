# ADR-041 — Third-party emulators through adb: functional gate, live view, scrubber

**Status:** Accepted · 2026-11-20

## Context

P0's device path speaks the Android emulator's gRPC controller (`-grpc 8554`), which BlueStacks,
LDPlayer and physical phones do not expose. With adb installed (Platform-Tools 37.0.1) and BlueStacks
5.22 ("polar") running Android 16/API 36 at 960x540, the harness needed a second, honestly-labelled
device path: capture frames, inject input, prove the screen changes, and show it live.

## Decision

**1. A separate backend, a separate gate.** `device/adb_device.py` captures `screencap` **without**
`-p` (16-byte header: width, height, format, colorspace, then RGBA) and injects `input tap/swipe/key`.
`AdbDoctor` gates target → boot → screen → non-blank frames → a tap on a real accessibility node in
Settings changing the screen. It is **not** the P0 doctor: the 55 fps budget is printed as a finding,
not averaged into a pass, and can only fail if `--min-fps` is given.

**2. Tap targets are accessibility nodes, not guesses.** The doctor opens Settings, dumps the hierarchy
with `uiautomator`, picks the first enabled clickable node smaller than 60 % of the screen, taps its
centre, and requires a luminance delta. BlueStacks' own launcher exposes *no* clickable nodes, which is
exactly why the check uses Settings.

**3. Live view is a local HTTP poll, not a stream.** `testerd live` serves one page, `/stats.json`,
`/history.json`, `/frame.jpg?index=…` (480 px JPEG) and `POST /tap`. The page polls once a second,
the slider walks the ring buffer, and clicking the image taps the device at that fraction.

**4. Bounded memory.** Full-resolution frames are ~2 MB each at 960x540 and ~8 MB at 1080p. The live
ring defaults to **48 frames** (~12 s at adb rates, ~100 MB at 960x540), and `capture-adb` buffers 32
while writing each frame to `.npy` + `.png`.

## Evidence (BlueStacks 5.22, `127.0.0.1:6610`, Android 16 / API 36, 960x540 @ 240 dpi)

| Check | Result |
|---|---|
| `adb-doctor` | target, boot, screen PASS · **3.73 fps** over 5.1 s (19 frames) · luminance std 77.8 |
| tap | `LinearLayout` at (479, 201) → delta **3.40** in **2140 ms** · HOME sent, Settings stopped |
| `live` | **4.0–4.3 fps**, 12.5 KB JPEG per frame, page and stats served while capturing |
| `capture-adb` | **31 frames** at **5.11 fps**, `.npy` + `.png` + manifest |

The 55 fps P0 budget is **not met and cannot be met by screencap**: PNG encoding costs 715 ms, raw
screencap 450 ms, and `input tap` 730 ms per call. There is no ffmpeg/PyAV/OpenCV on this machine to
decode `screenrecord`, and PyPI is proxy-blocked, so an H.264 path was not available to try.

## Alternatives

- **gRPC only.** Correct for AVDs, impossible for BlueStacks/LDPlayer/physical phones.
- **MJPEG stream.** More bandwidth and CPU for a source that produces 4 fps; a 1 s poll shows every
  frame that exists.
- **`screenrecord` → H.264 → decoder.** The only route to higher fps, but no decoder is installed and
  cannot be installed here. Recorded as the next attempt, not pretended.
- **Downscale frames at ingest.** Would cut memory 4x but also destroy the full-resolution tap/OCR
  evidence; the ring size is the cheaper bound.

## Negative

**This is an interactive path, not a reflex path.** At 4 fps the harness sees a quarter-second of
gameplay per second; at 2.1 s per tap it cannot close any loop P2 measures. The live page is
localhost-only with no authentication and can tap the device — anyone on the machine can drive it.
480 px JPEG hides 12 px text, so the page is for orientation, not OCR. Third-party emulators also
inject at the system `input` level rather than evdev, so schemes that depend on true multi-touch
timing (`rhythm_multitouch`) cannot be validated here. LDPlayer 9 was installed but its VM would not
start under the present hypervisor (Docker/WSL2/VBS active); that is a host configuration, not a
harness result.
