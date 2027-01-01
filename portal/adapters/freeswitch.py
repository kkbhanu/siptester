"""FreeSWITCH Event Socket (ESL) adapter with an allow-listed command surface."""

from __future__ import annotations

import socket
import time
from typing import Any

DEFAULT_PASSWORD = "ClueCon"
ALLOWED_PREFIXES = (
    "status", "version", "uptime", "sofia", "show", "fsctl", "reloadxml",
    "console", "module_exists", "hostname", "global_getvar", "global_setvar",
    "eval", "uuid_exists", "uuid_getvar", "list_users", "chat", "help",
    "strftime", "date", "getenv",
)


class EslError(Exception):
    pass


class EslClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8021,
                 password: str = "", timeout: float = 5.0) -> None:
        self.host = host
        self.port = int(port)
        self.password = password or DEFAULT_PASSWORD
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self.buffer = b""

    def connect(self) -> "EslClient":
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
            self.sock.settimeout(self.timeout)
        except OSError as exc:
            raise EslError(f"cannot connect to ESL {self.host}:{self.port}: {exc}") from exc
        frame = self._read_frame()
        if frame.get("headers", {}).get("content-type") != "auth/request":
            # Some servers send the auth request with different casing/params.
            pass
        self._send(f"auth {self.password}\n\n")
        reply = self._read_frame()
        text = (reply.get("body") or reply.get("headers", {}).get("reply-text", ""))
        if not str(text).startswith("+OK"):
            raise EslError(f"ESL authentication failed: {text or 'no reply'}")
        return self

    def _send(self, text: str) -> None:
        if not self.sock:
            raise EslError("ESL is not connected")
        self.sock.sendall(text.encode("utf-8"))

    def _read_frame(self) -> dict[str, Any]:
        if not self.sock:
            raise EslError("ESL is not connected")
        while b"\n\n" not in self.buffer and b"\r\n\r\n" not in self.buffer:
            try:
                chunk = self.sock.recv(65535)
            except socket.timeout:
                raise EslError("ESL read timeout") from None
            except OSError as exc:
                raise EslError(f"ESL read failed: {exc}") from exc
            if not chunk:
                raise EslError("ESL connection closed")
            self.buffer += chunk
        sep = b"\r\n\r\n" if b"\r\n\r\n" in self.buffer else b"\n\n"
        head, _, rest = self.buffer.partition(sep)
        headers: dict[str, str] = {}
        for line in head.decode("utf-8", "replace").replace("\r\n", "\n").split("\n"):
            if ":" in line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            length = 0
        while len(rest) < length:
            try:
                chunk = self.sock.recv(65535)
            except socket.timeout:
                raise EslError("ESL body read timeout") from None
            if not chunk:
                raise EslError("ESL connection closed during body")
            rest += chunk
        body = rest[:length].decode("utf-8", "replace")
        self.buffer = rest[length:]
        return {"headers": headers, "body": body}

    def api(self, command: str) -> str:
        self._send(f"api {command}\n\n")
        reply = self._read_frame()
        return reply.get("body") or reply.get("headers", {}).get("reply-text", "")

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


def is_allowed(command: str, custom_allow: list[str] | None = None) -> tuple[bool, str]:
    command = (command or "").strip()
    if not command:
        return False, "empty command"
    low = command.lower()
    blocked = ("originate", "bgapi", "sendmsg", "sendevent", "pause", "transfer",
               "uuid_kill", "hupall", "reloadacl")
    for item in blocked:
        if low.startswith(item):
            return False, f"{item} is blocked (call-affecting / event injection)"
    for prefix in ALLOWED_PREFIXES:
        if low == prefix or low.startswith(prefix + " "):
            return True, "allow-listed"
    for prefix in custom_allow or []:
        if prefix and low.startswith(prefix.lower()):
            return True, "custom allow-list"
    return False, ("command is not in the ESL allow-list. Add a prefix under "
                   "Settings → Adapters only if you trust this operator.")


def test(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or {}
    started = time.time()
    client = EslClient(settings.get("host", "127.0.0.1"), int(settings.get("port", 8021)),
                       settings.get("password", ""))
    try:
        client.connect()
        version = client.api("version").strip()
        status = client.api("status").strip()
        return {"ok": True, "version": version, "status": status[:4000],
                "duration_ms": round((time.time() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc),
                "duration_ms": round((time.time() - started) * 1000, 1)}
    finally:
        client.close()


def execute(settings: dict[str, Any], command: str) -> dict[str, Any]:
    allowed, reason = is_allowed(command, settings.get("custom_allow") or [])
    if not allowed:
        return {"ok": False, "blocked": True, "error": reason, "command": command}
    started = time.time()
    client = EslClient(settings.get("host", "127.0.0.1"), int(settings.get("port", 8021)),
                       settings.get("password", ""))
    try:
        client.connect()
        output = client.api(command.strip())
        return {"ok": True, "command": command, "output": output,
                "duration_ms": round((time.time() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "command": command,
                "duration_ms": round((time.time() - started) * 1000, 1)}
    finally:
        client.close()
