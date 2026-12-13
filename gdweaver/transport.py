"""Length-prefixed JSON-RPC 2.0 over a loopback TCP socket.

A connection that sees a malformed frame, a reply to the wrong request, a timeout or a
drop is closed for good: a desynchronised stream is never reused, and a request whose
outcome is unknown is never resent.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
from typing import Any, Callable

from .errors import (AuthenticationError, BridgeError, EngineLost, EngineTimeout,
                     ProtocolError)

MAX_FRAME = 64 * 1024 * 1024
DEBUG = bool(os.environ.get("GDWEAVER_DEBUG"))

__all__ = ["Connection", "BridgeError", "MAX_FRAME"]


class Connection:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, timeout: float = 60.0,
                 on_lost: Callable[[], tuple[int | None, str]] | None = None):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("the bridge only listens on loopback")
        self.timeout = timeout
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._next_id = 1
        self._lock = threading.Lock()
        self.closed = False
        self.close_reason = ""
        self._on_lost = on_lost  # returns (exit code, log tail) for error messages
        # traffic counters (gdweaver.bench reads them): requests, bytes each way, seconds in
        # JSON encoding and decoding on this side
        self.stats = {"requests": 0, "sent": 0, "received": 0, "encode_s": 0.0, "decode_s": 0.0}

    # -- low level ------------------------------------------------------------------
    def _send(self, obj: dict) -> None:
        t = time.perf_counter()
        data = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")
        st = self.stats
        st["encode_s"] += time.perf_counter() - t
        st["requests"] += 1
        st["sent"] += len(data) + 4
        if len(data) > MAX_FRAME:
            raise ProtocolError(f"request of {len(data)} bytes exceeds the {MAX_FRAME} byte frame limit")
        if DEBUG:
            print("gdweaver >>", data[:2000].decode("utf-8", "replace"))
        self.sock.sendall(struct.pack(">I", len(data)) + data)

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(min(n - len(buf), 1 << 20))
            if not chunk:
                raise ConnectionResetError("bridge closed the connection")
            buf += chunk
        return bytes(buf)

    def _recv(self) -> dict:
        (n,) = struct.unpack(">I", self._recv_exact(4))
        if n > MAX_FRAME:
            raise ProtocolError(f"reply frame of {n} bytes exceeds the {MAX_FRAME} byte limit")
        raw = self._recv_exact(n)
        if DEBUG:
            print("gdweaver <<", raw[:2000].decode("utf-8", "replace"))
        t = time.perf_counter()
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ProtocolError(f"malformed reply frame: {e}") from None
        self.stats["decode_s"] += time.perf_counter() - t
        self.stats["received"] += n + 4
        if not isinstance(msg, dict):
            raise ProtocolError("reply frame is not a JSON object")
        return msg

    def _lost(self, cls: type[EngineLost], message: str) -> EngineLost:
        self._shutdown(message)
        code, tail = (None, "")
        if self._on_lost is not None:
            try:
                code, tail = self._on_lost()
            except Exception:  # diagnostics only
                pass
        return cls(message, code, tail)

    def _shutdown(self, reason: str) -> None:
        if not self.closed:
            self.closed = True
            self.close_reason = reason
            try:
                self.sock.close()
            except OSError:
                pass

    # -- request/reply ---------------------------------------------------------------
    def call(self, method: str, params: dict | None = None, timeout: float | None = None) -> Any:
        with self._lock:
            if self.closed:
                raise EngineLost(f"connection is closed ({self.close_reason}); start a new session")
            rid = self._next_id
            self._next_id += 1
            self.sock.settimeout(timeout if timeout is not None else self.timeout)
            try:
                self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
                reply = self._recv()
            except socket.timeout:
                raise self._lost(EngineTimeout, f"no reply to '{method}' within "
                                 f"{timeout if timeout is not None else self.timeout} s; outcome unknown") from None
            except ProtocolError as e:
                self._shutdown(str(e))
                raise
            except (OSError, ConnectionError, struct.error) as e:
                raise self._lost(EngineLost, f"connection to Godot lost during '{method}' ({e}); "
                                 "outcome unknown, nothing was resent") from None
            if reply.get("jsonrpc") != "2.0":
                self._shutdown("bad reply")
                raise ProtocolError(f"reply is not JSON-RPC 2.0: {str(reply)[:200]}")
            if reply.get("id") != rid:
                err = reply.get("error") or {}
                self._shutdown("reply id mismatch")
                raise ProtocolError(f"reply id {reply.get('id')!r} does not match request {rid}"
                                    + (f": bridge said {err.get('message')}" if err else ""))
            if "error" in reply:
                rerr = reply["error"] or {}
                code = int(rerr.get("code", -1))
                cls = AuthenticationError if code == -32001 else BridgeError
                if code in (-32001, -32002):
                    self._shutdown(rerr.get("message", "rejected"))
                raise cls(code, rerr.get("message", ""), rerr.get("data"))
            if "result" not in reply:
                self._shutdown("bad reply")
                raise ProtocolError("reply has neither result nor error")
            return reply["result"]

    def close(self) -> None:
        self._shutdown("closed by client")
