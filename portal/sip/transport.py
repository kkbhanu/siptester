"""SIP transports: connected UDP, framed TCP and TLS."""

from __future__ import annotations

import ipaddress
import socket
import ssl
import time


class TransportError(Exception):
    pass


def resolve(host: str, port: int, kind: str = "udp") -> tuple[int, int, str, int]:
    socktype = socket.SOCK_STREAM if kind in {"tcp", "tls"} else socket.SOCK_DGRAM
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socktype)
    except OSError as exc:
        raise TransportError(f"cannot resolve {host}:{port}: {exc}") from exc
    if not infos:
        raise TransportError(f"no addresses for {host}:{port}")
    infos.sort(key=lambda info: 0 if info[0] == socket.AF_INET else 1)
    family, stype, proto, _, sockaddr = infos[0]
    return family, proto, sockaddr[0], sockaddr[1]  # type: ignore[return-value]


class SipTransport:
    """One connected transport per call. Not safe for concurrent use."""

    def __init__(self, host: str, port: int, proto: str = "udp", timeout: float = 5.0,
                 tls_verify: bool = False, local_host: str = "", local_port: int = 0) -> None:
        self.host = host
        self.port = int(port)
        self.proto = (proto or "udp").lower()
        self.timeout = timeout
        self.tls_verify = bool(tls_verify)
        self.local_host = local_host or ""
        self.local_port = int(local_port or 0)
        self.sock: socket.socket | None = None
        self.local_ip = ""
        self.local_port_actual = 0
        self._buffer = b""

    def connect(self) -> "SipTransport":
        if self.proto == "udp":
            family, _, addr, prt = resolve(self.host, self.port, "udp")
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(self.timeout)
            bind_host = self.local_host or ("0.0.0.0" if family == socket.AF_INET else "::")
            sock.bind((bind_host, self.local_port))
            sock.connect((addr, prt))
            self.sock = sock
        else:
            family, _, addr, prt = resolve(self.host, self.port, "tcp")
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            if self.local_host or self.local_port:
                bind_host = self.local_host or ("0.0.0.0" if family == socket.AF_INET else "::")
                sock.bind((bind_host, self.local_port))
            sock.connect((addr, prt))
            if self.proto == "tls":
                if self.tls_verify:
                    context = ssl.create_default_context()
                else:
                    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                try:
                    server_name = self.host
                    sock = context.wrap_socket(sock, server_hostname=server_name)
                except Exception as exc:
                    sock.close()
                    raise TransportError(f"TLS handshake failed: {exc}") from exc
            self.sock = sock
        try:
            local = self.sock.getsockname()
            self.local_ip = str(local[0])
            self.local_port_actual = int(local[1])
        except OSError:
            self.local_ip = "127.0.0.1"
            self.local_port_actual = 0
        if self.local_ip in {"0.0.0.0", "::"}:
            # A bound but unconnected socket; pick a loopback fallback.
            self.local_ip = "127.0.0.1"
        return self

    @property
    def connected(self) -> bool:
        return self.sock is not None

    def send(self, data: bytes) -> None:
        if not self.sock:
            raise TransportError("transport is not connected")
        try:
            if self.proto == "udp":
                self.sock.send(data)
            else:
                self.sock.sendall(data)
        except OSError as exc:
            raise TransportError(f"send failed: {exc}") from exc

    def recv(self, timeout: float | None = None) -> bytes:
        if not self.sock:
            raise TransportError("transport is not connected")
        deadline = time.monotonic() + (self.timeout if timeout is None else max(0.0, timeout))
        if self.proto == "udp":
            remaining = max(0.001, deadline - time.monotonic())
            self.sock.settimeout(remaining)
            try:
                data = self.sock.recv(65535)
            except socket.timeout:
                raise TimeoutError("receive timeout") from None
            except OSError as exc:
                raise TransportError(f"receive failed: {exc}") from exc
            if not data:
                raise TransportError("connection closed")
            return data
        # Stream: return exactly one SIP message using Content-Length framing.
        while True:
            message = self._extract_message()
            if message is not None:
                return message
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("receive timeout")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65535)
            except socket.timeout:
                raise TimeoutError("receive timeout") from None
            except OSError as exc:
                raise TransportError(f"receive failed: {exc}") from exc
            if not chunk:
                raise TransportError("connection closed")
            self._buffer += chunk
            if len(self._buffer) > 4 * 1024 * 1024:
                raise TransportError("stream buffer exceeds 4 MiB")

    def _extract_message(self) -> bytes | None:
        buf = self._buffer
        # Skip CRLF keep-alives between messages.
        while buf.startswith(b"\r\n") or buf.startswith(b"\n"):
            buf = buf.lstrip(b"\r\n")
        if not buf:
            self._buffer = buf
            return None
        header_end = buf.find(b"\r\n\r\n")
        sep = 4
        if header_end < 0:
            header_end = buf.find(b"\n\n")
            sep = 2
        if header_end < 0:
            self._buffer = buf
            return None
        head = buf[:header_end].decode("utf-8", "replace")
        length = 0
        found = False
        for line in head.replace("\r\n", "\n").split("\n")[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                if name.strip().lower() in {"content-length", "l"}:
                    try:
                        length = int(value.strip())
                        found = True
                    except ValueError:
                        pass
        if not found:
            length = 0
        total = header_end + sep + length
        if len(buf) < total:
            self._buffer = buf
            return None
        message = buf[:total]
        self._buffer = buf[total:]
        return message

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def __enter__(self) -> "SipTransport":
        return self.connect()

    def __exit__(self, *exc: object) -> None:
        self.close()


def is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text.strip("[]"))
        return True
    except ValueError:
        return False
