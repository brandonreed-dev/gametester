"""Configuration for the tester daemon.

Everything is environment-driven so a run can be reproduced in CI without editing files.
No secret has a default: the gRPC token must be supplied explicitly, because the emulator
generates and owns that token.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ENDPOINT = "localhost:8554"


@dataclass(frozen=True)
class Settings:
    endpoint: str = DEFAULT_ENDPOINT
    token: str | None = None
    token_file: Path | None = None
    timeout_s: float = 5.0
    data_root: Path = Path("H:/GameTester")
    capture_width: int = 480
    capture_height: int = 0
    ring_size: int = 240
    reconnect_backoff_s: float = 1.0

    def resolved_token(self) -> str | None:
        """Return the gRPC token from the explicit value or the token file."""
        if self.token:
            return self.token.strip()
        if self.token_file and self.token_file.is_file():
            return self.token_file.read_text(encoding="utf-8").strip()
        return None

    @classmethod
    def from_env(cls) -> "Settings":
        token_file = os.environ.get("GAMETESTER_GRPC_TOKEN_FILE")
        return cls(
            endpoint=os.environ.get("GAMETESTER_GRPC_ENDPOINT", DEFAULT_ENDPOINT),
            token=os.environ.get("GAMETESTER_GRPC_TOKEN"),
            token_file=Path(token_file) if token_file else None,
            timeout_s=float(os.environ.get("GAMETESTER_TIMEOUT_S", "5.0")),
            data_root=Path(os.environ.get("GAMETESTER_DATA_ROOT", "H:/GameTester")),
            capture_width=int(os.environ.get("GAMETESTER_CAPTURE_WIDTH", "480")),
            capture_height=int(os.environ.get("GAMETESTER_CAPTURE_HEIGHT", "0")),
            ring_size=int(os.environ.get("GAMETESTER_RING_SIZE", "240")),
            reconnect_backoff_s=float(os.environ.get("GAMETESTER_RECONNECT_BACKOFF_S", "1.0")),
        )
