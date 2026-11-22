# Minimal setup sample

1. Install the package (`Window → Package Manager → Add package from disk…`).
2. Add `MinimalStateProvider` to any object in the scene.
3. Assign `Player` to a transform (optional; defaults to origin).
4. Define `GAMETESTER_TELEMETRY` (`GameTester → Telemetry → Toggle GAMETESTER_TELEMETRY`).
5. Build and run on the emulator, then on the host:

```powershell
.venv\Scripts\testerd status
```

You should see the state stream arriving. To confirm end to end, add a `mark` call and look for it
in the run timeline:

```csharp
GameTesterTelemetry.Mark("sample_ready");
```

## What to look for

| Symptom | Likely cause |
|---|---|
| `hello` arrives but no `state` | provider not registered in `OnEnable`, or `FillState` never called |
| `capabilities` missing | no state tick has happened yet (sent lazily before the first state) |
| `PERMISSION_DENIED` on the host | emulator started with `-grpc-use-token` and the host has no token |
| No messages at all | Android build without `INTERNET` permission, or wrong host (`10.0.2.2` from an emulator) |
