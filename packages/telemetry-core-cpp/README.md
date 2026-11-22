# C++ telemetry core (canonical)

Protocol v1 serialization in standard C++17 with no engine types. These three files are the single
source of truth for every C++ SDK:

```
GameTesterCore.h        writer API, model structs, protocol function declarations
GameTesterJson.cpp      allocation-free JSON writer (UTF-8 pass-through, manual number formatting)
GameTesterProtocol.cpp  the nine message writers
```

## Copies

| Consumer | Copy |
|---|---|
| Unreal plugin | `engines/unreal/GameTesterTelemetry/Source/GameTesterTelemetry/Private/Core/` |
| Custom SDK | `engines/custom/core/` |

The copies exist so each artifact is **self-contained** when dropped into a project. They are
generated, never edited:

```powershell
python scripts/sync_telemetry_core.py          # update copies
python scripts/sync_telemetry_core.py --check  # fail on drift
```

`tests/test_core_sync.py` runs the drift check on every test run, so a hand-edited copy cannot be
committed.

## Why plain C++

The bytes on the wire are the part of an SDK that is worth testing, and testing them must not
require an engine install. The Unreal and custom harnesses compile these exact files with MSVC and
validate the output against `packages/telemetry-protocol/schema/v1.json`.

## Contract

- No exceptions, no RTTI, no STL containers, no dynamic allocation.
- Strings are UTF-8 and must outlive the write call.
- Capacities mirror the protocol: 64 entities, 16 affordances.
- Every writer opens and closes its own JSON object, so one `JsonWriter` is reused for every message.
