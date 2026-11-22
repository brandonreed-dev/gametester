#!/usr/bin/env python
"""Generate gRPC stubs for the vendored emulator proto.

`grpc_tools.protoc` writes `<name>_pb2_grpc.py` with an *absolute* import of the message
module. That works for a flat directory but not inside a package, so this script rewrites it
to a relative import. Regenerating is then a single command and never a manual edit.

Usage:
    .venv/Scripts/python scripts/gen_proto.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTO_DIR = ROOT / "packages" / "proto"
OUT_DIR = ROOT / "services" / "testerd" / "proto"
PROTO = "emulator_controller.proto"


def main() -> int:
    if not (PROTO_DIR / PROTO).exists():
        print(f"error: {PROTO_DIR / PROTO} not found", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "grpc_tools.protoc",
        f"-I{PROTO_DIR}",
        f"--python_out={OUT_DIR}",
        f"--grpc_python_out={OUT_DIR}",
        PROTO,
    ]
    print("running:", " ".join(cmd))
    subprocess.run(cmd, check=True)

    grpc_file = OUT_DIR / "emulator_controller_pb2_grpc.py"
    text = grpc_file.read_text(encoding="utf-8")
    patched, count = re.subn(
        r"^import emulator_controller_pb2 as",
        "from . import emulator_controller_pb2 as",
        text,
        flags=re.MULTILINE,
    )
    if count == 0:
        print("warning: no absolute import found; check the generated file", file=sys.stderr)
    grpc_file.write_text(patched, encoding="utf-8")

    init = OUT_DIR / "__init__.py"
    if not init.exists():
        init.write_text(
            '"""Generated gRPC stubs. Regenerate with scripts/gen_proto.py."""\n',
            encoding="utf-8",
        )

    print(f"stubs written to {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
