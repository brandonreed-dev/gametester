"""Crash and ANR signatures from logcat, normalised so one bug is one defect (FR-9.4).

The same crash logs differently every time: addresses move, PIDs change, line numbers shift with the
build, and a retry prints the same exception twice. A signature is what survives all of that — the
kind, the exception class, and the top frame in *our* code — so two occurrences group into one defect
and one defect keeps one id across runs.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

KINDS = ("crash", "anr", "native")

_TAG = re.compile(r"^[VDIWEFA]/\S+\(\s*\d+\):\s?")
_ADDRESS = re.compile(r"0x[0-9a-fA-F]+")
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{8,}\b")
_NUMBER = re.compile(r"\d+")
_EXCEPTION = re.compile(r"^([A-Za-z_$][\w$]*(?:\.[\w$]+)+)(?::\s*(.*))?$")
_FRAME = re.compile(r"^\s*at\s+([\w$.]+)\.([\w$<>]+)\(")
_NATIVE_FRAME = re.compile(r"#\d+\s+pc\s+\S+\s+\S*?([\w.+-]+\.so)\b")
_FATAL = re.compile(r"FATAL EXCEPTION:\s*(\S+)")
_ANR = re.compile(r"ANR in\s+([\w.]+)")
_REASON = re.compile(r"Reason:\s*(.*)")
_SIGNAL = re.compile(r"Fatal signal\s+(\d+)\s+\((\w+)\)")
_PROCESS = re.compile(r"Process:\s*([\w.]+)")
_FRAMEWORK_PREFIXES = ("java.", "javax.", "android.", "androidx.", "kotlin.", "com.android.")


@dataclass(frozen=True)
class CrashEvent:
    kind: str
    signature: str
    title: str
    line_index: int
    detail: str

    @property
    def defect_id(self) -> str:
        return hashlib.sha1(self.signature.encode("utf-8")).hexdigest()[:12]


def normalise(text: str) -> str:
    """Strip what changes between identical occurrences: addresses, hex, numbers, whitespace."""
    text = _TAG.sub("", text).strip()
    # Placeholders carry no digits, or the number pass would rewrite its own output ("0x?" -> "Nx?").
    text = _ADDRESS.sub("<addr>", text)
    text = _LONG_HEX.sub("<hex>", text)
    text = re.sub(r"\s+", " ", text)
    return _NUMBER.sub("N", text)


def _is_framework(class_name: str) -> bool:
    return class_name.startswith(_FRAMEWORK_PREFIXES)


class LogcatScanner:
    """Find crashes, ANRs and native signals, and reduce each to a stable signature."""

    def __init__(self, lookahead: int = 12) -> None:
        self.lookahead = max(1, int(lookahead))

    def scan(self, lines: list[str] | tuple[str, ...]) -> list[CrashEvent]:
        lines = list(lines)
        events: list[CrashEvent] = []
        index = 0
        while index < len(lines):
            line = _TAG.sub("", lines[index]).strip()
            event = (
                self._java_crash(lines, index)
                or self._anr(lines, index)
                or self._native_crash(lines, index)
            )
            if event is not None:
                events.append(event)
            index += 1
        return events

    def _window(self, lines: list[str], index: int) -> list[str]:
        return lines[index : index + self.lookahead]

    def _java_crash(self, lines: list[str], index: int) -> CrashEvent | None:
        match = _FATAL.search(_TAG.sub("", lines[index]))
        if match is None:
            return None

        window = self._window(lines, index)
        process = ""
        exception = ""
        message = ""
        frames: list[tuple[str, str]] = []
        for raw in window:
            text = _TAG.sub("", raw).strip()
            proc = _PROCESS.search(text)
            if proc and not process:
                process = proc.group(1)
            if not exception:
                candidate = _EXCEPTION.match(text)
                if candidate:
                    exception, message = candidate.group(1), candidate.group(2) or ""
                    continue
            frame = _FRAME.match(text)
            if frame:
                frames.append((frame.group(1), frame.group(2)))

        if not exception or not frames:
            return None

        app_frames = [frame for frame in frames if process and frame[0].startswith(process)]
        chosen = app_frames[0] if app_frames else next(
            (frame for frame in frames if not _is_framework(frame[0])), frames[0]
        )
        frame_text = f"{chosen[0]}.{chosen[1]}"
        signature = f"crash:{exception}:{frame_text}"
        detail = normalise(message)
        title = f"{exception} at {frame_text}" + (f": {detail}" if detail else "")
        return CrashEvent("crash", signature, title, index, detail)

    def _anr(self, lines: list[str], index: int) -> CrashEvent | None:
        match = _ANR.search(_TAG.sub("", lines[index]))
        if match is None:
            return None

        reason = ""
        for raw in self._window(lines, index):
            found = _REASON.search(_TAG.sub("", raw))
            if found:
                reason = normalise(found.group(1))
                break
        signature = f"anr:{match.group(1)}:{reason or 'unknown'}"
        title = f"ANR in {match.group(1)}" + (f": {reason}" if reason else "")
        return CrashEvent("anr", signature, title, index, reason)

    def _native_crash(self, lines: list[str], index: int) -> CrashEvent | None:
        match = _SIGNAL.search(_TAG.sub("", lines[index]))
        if match is None:
            return None

        library = ""
        for raw in self._window(lines, index):
            found = _NATIVE_FRAME.search(raw)
            if found:
                library = found.group(1)
                break
        signal_name = match.group(2)
        signature = f"native:{signal_name}:{library or 'unknown'}"
        title = f"native {signal_name}" + (f" in {library}" if library else "")
        return CrashEvent("native", signature, title, index, f"signal {match.group(1)}")
