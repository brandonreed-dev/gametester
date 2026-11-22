# Game profiles

One directory per game (or per level cluster in a large game):

```
game_profiles/<game>/
├─ profile.yaml     what the game is: engine, targets, screens, goals, checks, coverage
├─ input.yaml       how it is played: control scheme, regions, hands, timing, verification
├─ handbook.md      domain knowledge for the planner: controls, screen map, timings, gotchas
├─ goldens/         visual baselines for HUD/region checks
└─ calibration/     clock.json, latency.json, input.json produced by `testerd calibrate`
```

Start from `_template/`:

```powershell
Copy-Item -Recurse game_profiles/_template game_profiles/mygame
# then edit id, engine, builds, package_id, screens, goals, features
```

## Rules

1. **`targets.*.validated` is earned, not assumed.** Set it to `true` only after
   `testerd doctor` passes the smoke gate on that engine × target combination.
2. **Screen IDs must be stable.** Telemetry `scene`/`ui.screen` values take precedence; vision
   aliases are the fallback for `blackbox` runs.
3. **Goals are verifiable.** Every goal needs a `verify` that can fail — a screen, an event, a
   telemetry predicate, or a visual golden.
4. **Calibration is versioned with the profile.** Re-run `testerd calibrate` after any change to
   resolution, GPU mode, engine version, or host hardware.
5. **Purchases stay in the sandbox.** `handbook.md` must state how monetisation is mocked; the
   scheduler enforces `forbid_actions_on` regardless.
6. **`arm` targets cannot assert timing.** `timing_assertions: false` is not a suggestion.
