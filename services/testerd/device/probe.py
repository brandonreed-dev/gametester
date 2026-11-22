"""Host-side target probe: what is installed, what is connected, what is listening.

`doctor` talks to the emulator over gRPC and is the acceptance gate; this module answers the
question before it — is there anything to talk to? adb arrived via WinGet, whose shim directory is
only on the *user* PATH, so every lookup falls back to the SDK and WinGet install locations rather
than trusting `PATH` (a stale shell is the normal case, not the exception).
"""
from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

ADB_NAME = "adb.exe" if os.name == "nt" else "adb"
EMULATOR_NAME = "emulator.exe" if os.name == "nt" else "emulator"
WINGET_ADB_GLOB = "Microsoft/WinGet/Packages/Google.PlatformTools*/platform-tools/adb.exe"


def _home(env: dict) -> Path:
    return Path(env.get("USERPROFILE") or env.get("HOME") or "~").expanduser()


def _sdk_dirs(env: dict) -> list[Path]:
    dirs = []
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = env.get(key)
        if value:
            dirs.append(Path(value))
    home = _home(env)
    dirs.extend([home / "AppData" / "Local" / "Android" / "Sdk", home / "Android" / "Sdk"])
    return dirs


def find_adb(*, env: dict | None = None, which=shutil.which, globber=glob.glob) -> str | None:
    """PATH first, then the SDK, then the WinGet package (which is on the user PATH only)."""
    found = which("adb")
    if found:
        return found
    env = dict(os.environ if env is None else env)
    for directory in _sdk_dirs(env):
        candidate = directory / "platform-tools" / ADB_NAME
        if candidate.is_file():
            return str(candidate)
    local = env.get("LOCALAPPDATA")
    if local:
        pattern = str(Path(local) / WINGET_ADB_GLOB)
        for match in sorted(globber(pattern)):
            if Path(match).is_file():
                return match
    return None


def find_emulator(*, env: dict | None = None, which=shutil.which) -> str | None:
    found = which("emulator")
    if found:
        return found
    env = dict(os.environ if env is None else env)
    for directory in _sdk_dirs(env):
        candidate = directory / "emulator" / EMULATOR_NAME
        if candidate.is_file():
            return str(candidate)
    return None


def discover_avds(*, env: dict | None = None) -> tuple[str, ...]:
    env = dict(os.environ if env is None else env)
    folder = _home(env) / ".android" / "avd"
    if not folder.is_dir():
        return ()
    return tuple(sorted(path.stem for path in folder.glob("*.ini")))


@dataclass(frozen=True)
class DeviceTarget:
    serial: str
    state: str
    detail: str = ""

    @property
    def online(self) -> bool:
        return self.state == "device"

    def as_dict(self) -> dict:
        return {"serial": self.serial, "state": self.state, "detail": self.detail}


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool | None
    detail: str = ""

    def render(self) -> str:
        mark = "INFO" if self.ok is None else ("PASS" if self.ok else "FAIL")
        suffix = f"  ({self.detail})" if self.detail else ""
        return f"[{mark}] {self.name}{suffix}"

    def as_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


class Adb:
    """Thin, injectable wrapper: tests hand it a fake `run` and never touch a device."""

    def __init__(self, path: str, *, timeout: float = 8.0, run=subprocess.run) -> None:
        self.path = path
        self.timeout = float(timeout)
        self._run = run

    def run(self, *args: str) -> tuple[int, str, str]:
        completed = self._run(
            [self.path, *args],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            encoding="utf-8",
            errors="replace",
        )
        return completed.returncode, completed.stdout or "", completed.stderr or ""

    def version(self) -> tuple[str, str]:
        code, out, err = self.run("version")
        if code != 0:
            return "", (err or out).strip() or f"exit {code}"
        for line in out.splitlines():
            if line.strip().lower().startswith("version "):
                return line.split(None, 1)[1].strip(), ""
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        return (lines[1] if len(lines) > 1 else lines[0] if lines else ""), ""

    def devices(self) -> tuple[DeviceTarget, ...]:
        code, out, err = self.run("devices", "-l")
        if code != 0:
            raise RuntimeError((err or out).strip() or f"adb devices exited {code}")
        targets = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line.lower().startswith("list of devices") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            targets.append(DeviceTarget(parts[0], parts[1], " ".join(parts[2:])))
        return tuple(targets)

    def android_release(self, serial: str) -> str:
        code, out, _err = self.run("-s", serial, "shell", "getprop", "ro.build.version.release")
        return out.strip() if code == 0 else ""

    def api_level(self, serial: str) -> str:
        code, out, _err = self.run("-s", serial, "shell", "getprop", "ro.build.version.sdk")
        return out.strip() if code == 0 else ""


def port_open(host: str, port: int, *, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass
class ProbeReport:
    adb_path: str | None
    adb_version: str
    emulator_path: str | None
    avds: tuple[str, ...]
    targets: tuple[DeviceTarget, ...]
    checks: list[Check] = field(default_factory=list)

    @property
    def online(self) -> tuple[DeviceTarget, ...]:
        return tuple(target for target in self.targets if target.online)

    @property
    def ready(self) -> bool:
        return all(check.ok for check in self.checks if check.ok is not None)

    def render(self) -> str:
        lines = [check.render() for check in self.checks]
        lines.append("")
        lines.append("RESULT: READY" if self.ready else "RESULT: NOT READY")
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {
            "ready": self.ready,
            "adb": {"path": self.adb_path, "version": self.adb_version},
            "emulator": {"path": self.emulator_path, "avds": list(self.avds)},
            "targets": [target.as_dict() for target in self.targets],
            "checks": [check.as_dict() for check in self.checks],
        }


def probe(
    *,
    adb_path: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8554,
    env: dict | None = None,
    adb: Adb | None = None,
    opener=port_open,
) -> ProbeReport:
    env = dict(os.environ if env is None else env)
    path = adb_path or (adb.path if adb is not None else find_adb(env=env))
    emulator_path = find_emulator(env=env)
    avds = discover_avds(env=env)
    report = ProbeReport(path, "", emulator_path, avds, ())

    if path is None:
        report.checks.append(
            Check("adb", False, "not on PATH, in an SDK folder, or in the WinGet package")
        )
        report.checks.append(Check("device", False, "cannot list devices without adb"))
        report.checks.append(Check("gRPC endpoint", False, f"nothing to talk to at {host}:{port}"))
        return report

    client = adb or Adb(path)
    try:
        version, problem = client.version()
    except (OSError, subprocess.SubprocessError) as exc:
        version, problem = "", str(exc)
    report.adb_version = version
    report.checks.append(Check("adb", not problem, version or problem))

    try:
        targets = client.devices()
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        targets = ()
        report.checks.append(Check("device", False, f"adb devices failed: {exc}"))
    else:
        report.targets = targets
        online = report.online
        if online:
            names = ", ".join(target.serial for target in online)
            report.checks.append(Check("device", True, f"{len(online)} online: {names}"))
        elif targets:
            states = ", ".join(f"{target.serial} {target.state}" for target in targets)
            hint = (
                "accept the RSA prompt on the phone"
                if any(target.state == "unauthorized" for target in targets)
                else "device is not usable"
            )
            report.checks.append(Check("device", False, f"{states}; {hint}"))
        else:
            report.checks.append(
                Check("device", False, "no devices; start an emulator or plug in a phone")
            )

    online = report.online
    if online:
        serial = online[0].serial
        level = client.api_level(serial)
        release = client.android_release(serial)
        detail = " · ".join(
            part
            for part in (f"API {level}" if level else "", f"Android {release}" if release else "")
            if part
        )
        report.checks.append(Check("android", bool(level), detail or "getprop returned nothing"))
    else:
        report.checks.append(Check("android", None, "skipped: no online device"))

    report.checks.append(
        Check(
            "emulator binary",
            None,
            emulator_path
            if emulator_path
            else "not installed; only a connected phone can serve as a target here",
        )
    )
    report.checks.append(
        Check("AVDs", None, f"{len(avds)}: {', '.join(avds)}" if avds else "none")
    )

    open_now = opener(host, port)
    report.checks.append(
        Check(
            "gRPC endpoint",
            open_now,
            f"{host}:{port} open"
            if open_now
            else f"{host}:{port} refused — doctor needs an emulator started with -grpc {port}",
        )
    )
    return report
