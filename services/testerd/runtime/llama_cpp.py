"""llama.cpp runtime: spawn `llama-server`, gate on /health, read identity from /props (FR-12.7).

`Slot` (ADR-021) owns the swap transaction; this class owns one process. The split is what makes the
swap testable without a 4 GB download: the process launcher and the HTTP client are injected, so the
tests drive a fake process and a fake `/health` while production drives `subprocess` and `urllib`.

Identity comes from `/props` (`model_alias`, else `model_path` without the extension). The slot
compares it to the requested bundle because llama.cpp's real failure mode is a server that *keeps the
old model* when a load fails — a swap that looks successful while serving something else.

Standard library only, and the loopback probes bypass `HTTP_PROXY` unconditionally: `urllib` honours
it even for 127.0.0.1, the trap that has already turned one loopback call into a proxy ticket.
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from ..registry.bundles import Bundle
from .swap import Runtime

Locate = Callable[[str], tuple[Path, "Path | None", "Path | None"]]


class BundleNotServable(RuntimeError):
    """The alias is unknown, or the bundle has no base GGUF to load."""


@dataclass(frozen=True)
class LlamaCppConfig:
    executable: str = "llama-server"
    host: str = "127.0.0.1"
    port: int = 8080
    ctx_size: int = 8192
    gpu_layers: int = -1
    threads: int | None = None
    no_webui: bool = True
    extra_args: tuple[str, ...] = ()
    # Flags for one bundle only: `--reasoning-budget 0` for a thinking model, a tokenizer override for
    # a converter that tagged its vocabulary wrongly. Keyed by alias so nothing leaks across bundles.
    per_model_args: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    log_file: Path | None = None
    probe_timeout_s: float = 2.0
    stop_grace_s: float = 5.0

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def command(
        self,
        base: Path,
        projector: Path | None = None,
        draft: Path | None = None,
        *,
        alias: str | None = None,
    ) -> list[str]:
        args = [
            self.executable,
            "--model",
            str(base),
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--ctx-size",
            str(self.ctx_size),
            "--n-gpu-layers",
            str(self.gpu_layers),
        ]
        if self.no_webui:
            args.append("--no-webui")
        if projector is not None:
            args += ["--mmproj", str(projector)]
        if draft is not None:
            args += ["--model-draft", str(draft)]
        if self.threads is not None:
            args += ["--threads", str(self.threads)]
        if self.log_file is not None:
            # Without this the child's output goes to DEVNULL and a load failure is just an exit code:
            # "mismatch between text model (n_embd = 4096) and mmproj (n_embd = 2560)" never surfaces.
            args += ["--log-file", str(self.log_file)]
        args += list(self.extra_args)
        if alias is not None:
            args += list(self.per_model_args.get(alias, ()))
        return args


def locator_from_bundles(bundles: Mapping[str, Bundle]) -> Locate:
    """Turn a discovered bundle map into the `locate` callable the runtime needs."""

    def locate(alias: str) -> tuple[Path, Path | None, Path | None]:
        bundle = bundles.get(alias)
        if bundle is None:
            raise BundleNotServable(f"no bundle named {alias!r}")
        if not bundle.usable or bundle.base is None:
            raise BundleNotServable(f"bundle {alias!r} is {bundle.kind}: {bundle.reason}")
        return bundle.base, bundle.projector, bundle.draft

    return locate


def _spawn(args: list[str]) -> subprocess.Popen:
    """Start a detached server process whose output cannot fill a pipe and block it."""
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
    )


def _decode(raw: bytes) -> dict:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


class LlamaCppRuntime(Runtime):
    """One `llama-server` process, started for one bundle, stopped on the way to the next."""

    name = "llama_cpp"

    def __init__(
        self,
        config: LlamaCppConfig,
        locate: Locate,
        *,
        launcher: Callable[[list[str]], subprocess.Popen] | None = None,
        opener=None,
    ) -> None:
        self.config = config
        self.locate = locate
        self._launch = launcher or _spawn
        # Loopback must never go through the system proxy — `urllib` would route 127.0.0.1 through
        # HTTP_PROXY and turn a health probe into a ticket to somewhere else.
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        self._open = opener
        self.process: subprocess.Popen | None = None
        self.bundle: str | None = None
        self.command: list[str] | None = None

    def start(self, bundle: str) -> None:
        if self.process is not None:
            raise RuntimeError(f"already serving {self.bundle}; stop() before starting another")
        base, projector, draft = self.locate(bundle)
        self.command = self.config.command(base, projector, draft, alias=bundle)
        self.process = self._launch(list(self.command))
        self.bundle = bundle

    def healthy(self) -> bool:
        status, payload = self._get("/health")
        return status == 200 and str(payload.get("status", "")).lower() == "ok"

    def identity(self) -> str | None:
        status, payload = self._get("/props")
        if status != 200:
            return None
        alias = payload.get("model_alias")
        if isinstance(alias, str) and alias.strip():
            alias = alias.strip()
            # llama-server defaults `model_alias` to the model path; the stem is the name.
            if "/" in alias or "\\" in alias:
                return Path(alias).stem
            return alias
        path = payload.get("model_path")
        if isinstance(path, str) and path.strip():
            return Path(path).stem
        return None

    def failure(self) -> str | None:
        """A dead process fails the warmup in one poll instead of burning the whole timeout."""
        if self.process is None:
            return None
        code = self.process.poll()
        if code is None:
            return None
        return f"llama-server exited with code {code}"

    def stop(self) -> None:
        process, self.process = self.process, None
        self.bundle = None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=self.config.stop_grace_s)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=self.config.stop_grace_s)

    def _get(self, path: str) -> tuple[int, dict]:
        try:
            with self._open(self.config.base_url + path, timeout=self.config.probe_timeout_s) as response:
                # `getattr` would evaluate the `getcode()` default eagerly, so ask explicitly.
                status = getattr(response, "status", None)
                if status is None:
                    status = response.getcode()
                return int(status), _decode(response.read())
        except urllib.error.HTTPError as exc:
            try:
                return int(exc.code), _decode(exc.read())
            except Exception:  # noqa: BLE001 - the body is diagnostic only
                return int(exc.code), {}
        except Exception:  # noqa: BLE001 - unreachable, refused, timed out: all "not healthy yet"
            return 0, {}
