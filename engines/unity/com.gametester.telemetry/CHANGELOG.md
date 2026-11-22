# Changelog

## 0.1.0 — 2026-11-19

Initial implementation of telemetry protocol v1.

- Unity-free core: allocation-free JSON writer, bounded message ring, UDP/TCP senders, frame stats.
- Unity adapter: auto-bootstrap, state pump, perf pump, legacy touch echo, marks/events/asserts.
- Build variants are driven by `GAMETESTER_TELEMETRY` and are independent of development builds.
- Editor menu to toggle the define and emit a test mark.
- .NET validation harness for the core.
