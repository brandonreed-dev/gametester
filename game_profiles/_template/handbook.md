# My Game — tester handbook

This file is the tester's *domain knowledge*. It is chunked, embedded, and retrieved into the
planner's context. Keep it short, factual, and specific. Cite nothing you are not sure about.

## Overview

- Genre: twin-stick action
- Session length: ~12 minutes to first level clear
- Platform: Android, landscape, 1080×2400 reference

## Controls

- Left joystick moves the player.
- Right joystick aims; the weapon fires automatically while an enemy is in range.
- Tap the reload button (bottom right) when the magazine is empty.
- Pause is the top-right button; it is small and easy to miss.

## Screen map

| Screen | How to recognise it | How to leave |
|---|---|---|
| Boot | studio logo on black | wait ≤ 5 s |
| Main menu | "PLAY" button centre-bottom | tap PLAY |
| Tutorial | arrow prompts, no HUD | follow prompts |
| Level HUD | health bar top-left, ammo bottom-right | finish objective |
| Pause | dimmed scene, "RESUME" | tap RESUME |
| Results | stars, "NEXT" button | tap NEXT |

## Objectives

1. Tutorial: move, aim, fire, reload. No fail state.
2. Level 1: defeat 12 enemies. Two waves; wave 2 spawns two elites.
3. Level 2: escort objective. Failure restarts the level.

## Known timings

- Wave 2 spawns ~4 s after the last wave-1 enemy dies.
- Reload takes 1.4 s; firing is blocked during reload.
- Results screen auto-advances after 30 s if untouched.

## Gotchas for automation

- The tutorial tooltip blocks input for 600 ms after it appears.
- The aim stick has a 0.08 dead zone; smaller inputs are ignored by the game.
- Tapping the pause button twice quickly opens and closes pause (debounce is 250 ms).
- A "connection lost" dialog can appear on the first launch if the test account is not signed in.

## Coverage checklist

- [ ] Tutorial completed without skipping
- [ ] Settings menu opened; toggled music and vibration
- [ ] Pause and resume mid-combat
- [ ] Backgrounded for 10 s and resumed
- [ ] Battery below 15 % (state must degrade gracefully)
- [ ] Network loss during level 1 (offline banner, no crash)
- [ ] Sandbox purchase flow completed and cancelled

## Sandbox rules

- Purchases are mocked; never use a real payment method.
- Test account only; do not touch leaderboards.
