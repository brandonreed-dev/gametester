# Personas

Persona files are **data**, not code. The motor and session layers sample from them; nothing here
requires an implementation change to add, tune or remove a persona.

| Persona | Use for | Character |
|---|---|---|
| [`first_timer`](first_timer.yaml) | tutorial and first-session funnel | slow, error-prone, persistent, reads everything |
| [`casual_35yo`](casual_35yo.yaml) | default UX validation | deliberate, moderately accurate, gives up after repeated failure |
| [`skilled_speedrunner`](skilled_speedrunner.yaml) | timing-sensitive regression, physics/collision stress | fast, accurate, exploits known patterns |
| [`impatient_whale`](impatient_whale.yaml) | monetisation funnels (sandbox), input debouncing | fast, skips text, double-taps, low patience |

## Schema

| Block | Fields |
|---|---|
| `reaction` | distribution, median_ms, sigma, simple_stimulus_ms, choice_penalty_ms, attention_lapses |
| `motor` | tap_sigma_px, speed_accuracy_k, hold_ms, pressure, overshoot_probability, path_curvature, stick_sigma, stick_update_hz |
| `reading` | screen_transition_pause_ms, dialog_pause_ms, tooltip_probability |
| `session` | apm_cap, min_inter_tap_ms, retry_after_failure, rage_quit_after_failures, idle_break, background_probability_per_10_min, exploration_bias |
| `errors` | misclick_probability, wrong_control_probability, double_tap_probability |

## Rules

1. **Timing values are medians** unless the field name says otherwise. Distributions are sampled, not
   averaged.
2. **`human` mode only.** Coverage and regression runs use `optimal`; a failure under a persona is a
   UX finding, not a defect (SPEC FR-7.5).
3. **Guardrails outrank personas.** `apm_cap` and `min_inter_tap_ms` are enforced by the scheduler;
   a persona cannot request faster input than the ceiling.
4. **Calibrate from real data** when possible: `testerd persona fit --session <recording>` produces a
   persona that reproduces the source session within 10 % on its own metrics.
5. **Never tune a persona to make a test pass.** If the game feels unfair at a plausible human speed,
   that is the finding.
