"""UDP + TCP listener for protocol v1 telemetry.

The emulator's guest reaches the host through `10.0.2.2`, which QEMU maps to the host loopback, and
a physical device reaches it through `adb reverse`. Both therefore arrive on `127.0.0.1`, which is
the default bind address — no LAN exposure and no firewall prompt.

Both sockets are optional at runtime: UDP carries lossy state/perf, TCP carries reliable events. A
missing or malformed message increments a counter and never raises into the capture loop.
"""
from __future__ import annotations

import socket
import threading
import time
from collections import Counter, deque

from .messages import TelemetryMessage, parse

READ_TIMEOUT_S = 0.2
MAX_DATAGRAM = 65535
RECV_CHUNK = 8192


class TelemetryIngest:
    def __init__(
        self,
        host: str = "127.0.0.1",
        udp_port: int | None = 9871,
        tcp_port: int | None = 9872,
        max_messages: int = 5000,
    ) -> None:
        self.host = host
        self._requested_udp = udp_port
        self._requested_tcp = tcp_port
        self.max_messages = max_messages

        self.udp_port = udp_port
        self.tcp_port = tcp_port

        self._messages: deque[TelemetryMessage] = deque(maxlen=max_messages)
        self._condition = threading.Condition()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._udp_socket: socket.socket | None = None
        self._tcp_socket: socket.socket | None = None
        self._next_index = 0

        self.counts: Counter[str] = Counter()
        self.parse_errors = 0
        self.invalid_messages = 0
        self.connections = 0

    # -- lifecycle ---------------------------------------------------------------------

    def start(self) -> "TelemetryIngest":
        if self._udp_socket is not None or self._tcp_socket is not None:
            return self

        if self._requested_udp is not None:
            self._udp_socket = self._bind_udp()
            self.udp_port = self._udp_socket.getsockname()[1]
            self._spawn(self._udp_loop, "gametester-udp")

        if self._requested_tcp is not None:
            self._tcp_socket = self._bind_tcp()
            self.tcp_port = self._tcp_socket.getsockname()[1]
            self._spawn(self._tcp_loop, "gametester-tcp")

        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        for sock in (self._udp_socket, self._tcp_socket):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self._udp_socket = None
        self._tcp_socket = None

        for thread in list(self._threads):
            thread.join(timeout)
        self._threads.clear()

    def __enter__(self) -> "TelemetryIngest":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- sockets -----------------------------------------------------------------------

    def _bind_udp(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self._requested_udp))
        sock.settimeout(READ_TIMEOUT_S)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
        return sock

    def _bind_tcp(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self._requested_tcp))
        sock.listen(4)
        sock.settimeout(READ_TIMEOUT_S)
        return sock

    def _spawn(self, target, name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        self._threads.append(thread)

    # -- loops -------------------------------------------------------------------------

    def _udp_loop(self) -> None:
        sock = self._udp_socket
        while not self._stop.is_set() and sock is not None:
            try:
                payload, _ = sock.recvfrom(MAX_DATAGRAM)
            except socket.timeout:
                continue
            except OSError:
                break
            self._ingest(payload)

    def _tcp_loop(self) -> None:
        sock = self._tcp_socket
        while not self._stop.is_set() and sock is not None:
            try:
                connection, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            self.connections += 1
            thread = threading.Thread(
                target=self._read_connection,
                args=(connection,),
                name="gametester-tcp-conn",
                daemon=True,
            )
            thread.start()

    def _read_connection(self, connection: socket.socket) -> None:
        buffer = b""
        connection.settimeout(READ_TIMEOUT_S)
        try:
            while not self._stop.is_set():
                try:
                    chunk = connection.recv(RECV_CHUNK)
                except socket.timeout:
                    continue
                except OSError:
                    break

                if not chunk:
                    break

                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    if line.strip():
                        self._ingest(line)
        finally:
            try:
                connection.close()
            except OSError:
                pass

    # -- ingestion ---------------------------------------------------------------------

    def _ingest(self, payload: bytes) -> None:
        now_monotonic = time.monotonic()
        now_epoch_ms = time.time() * 1000.0

        try:
            message = parse(payload, now_monotonic, now_epoch_ms, index=self._next_index)
        except (ValueError, UnicodeDecodeError):
            self.parse_errors += 1
            return

        if message.validate():
            self.invalid_messages += 1

        with self._condition:
            self._next_index += 1
            self._messages.append(message)
            self.counts[message.type] += 1
            self._condition.notify_all()

    # -- queries -----------------------------------------------------------------------

    def snapshot(self) -> list[TelemetryMessage]:
        with self._condition:
            return list(self._messages)

    def of_type(self, message_type: str) -> list[TelemetryMessage]:
        with self._condition:
            return [message for message in self._messages if message.type == message_type]

    def wait_for(
        self,
        message_type: str,
        predicate=None,
        timeout: float = 5.0,
        after_index: int = 0,
    ) -> TelemetryMessage | None:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for message in self._messages:
                    if message.index < after_index:
                        continue
                    if message.type != message_type:
                        continue
                    if predicate is not None and not predicate(message):
                        continue
                    return message

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)

    def stats(self) -> dict:
        return {
            "udp_port": self.udp_port,
            "tcp_port": self.tcp_port,
            "messages": len(self._messages),
            "counts": dict(self.counts),
            "parse_errors": self.parse_errors,
            "invalid_messages": self.invalid_messages,
            "connections": self.connections,
        }
