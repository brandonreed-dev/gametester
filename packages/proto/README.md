# Vendored emulator proto

`emulator_controller.proto` is copied **unmodified** from the Android emulator source:

- Repository: `platform/external/qemu`
- Branch: `emu-master-dev`
- Path: `android/android-grpc/services/emulator-controller/proto/emulator_controller.proto`
- Retrieved: 2026-11-19
- License: Apache-2.0 (header retained in the file)

The file is kept byte-identical to upstream so it can be diffed when the emulator changes. Do not
edit it by hand. The emulator's own comment calls the service "experimental… the service definition
might change without notice", which is exactly why it is vendored and pinned here.

## Regenerating stubs

```powershell
.venv/Scripts/python scripts/gen_proto.py
```

This writes `services/testerd/proto/emulator_controller_pb2.py`,
`emulator_controller_pb2_grpc.py` and `.pyi` files, then rewrites the generated absolute import to a
relative one so the stubs work inside the `testerd.proto` package.

## Checking for upstream drift

```powershell
curl -s "https://android.googlesource.com/platform/external/qemu/+/refs/heads/emu-master-dev/android/android-grpc/services/emulator-controller/proto/emulator_controller.proto?format=TEXT" |
  base64 -d > /tmp/upstream.proto
diff -u packages/proto/emulator_controller.proto /tmp/upstream.proto
```

If upstream changed, regenerate the stubs and re-run the conformance tests before updating the
pinned copy.
