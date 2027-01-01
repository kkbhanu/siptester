#!/usr/bin/env python3
"""Minimal FreeSWITCH Event Socket (ESL) monitor and originator.

No third-party dependencies. Connect to mod_event_socket (default 8021) and:
  - authenticate
  - subscribe to channel events
  - print active channels
  - optionally originate a test call

Usage:
  python esl_monitor.py --host 127.0.0.1 --port 8021 --password ClueCon --originate user/1001 9192
"""

import argparse
import socket
import sys

EOL = "\n\n"


class ESL:
    def __init__(self, host: str, port: int):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.fd = self.sock.makefile("rb")

    def command(self, cmd: str) -> str:
        self.sock.sendall((cmd + EOL).encode("utf-8"))
        chunks = []
        while True:
            line = self.fd.readline()
            if not line:
                break
            chunks.append(line)
            if line in (b"\n", b"\r\n"):
                break
        return b"".join(chunks).decode("utf-8", errors="replace")

    def close(self):
        self.fd.close()
        self.sock.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8021)
    ap.add_argument("--password", default="ClueCon")
    ap.add_argument("--originate", nargs=2, metavar=("FROM", "TO"),
                    help="e.g. --originate user/1001 9192")
    args = ap.parse_args()

    esl = ESL(args.host, args.port)
    try:
        auth = esl.command(f"auth {args.password}")
        if "+OK" not in auth:
            print("Auth failed:", auth, file=sys.stderr)
            return 1
        print("Authenticated.")

        events = esl.command(
            "event plain CHANNEL_CREATE CHANNEL_ANSWER CHANNEL_HANGUP"
        )
        print("Subscribed:", events.strip().splitlines()[0])

        print("--- show channels ---")
        print(esl.command("show channels"))

        if args.originate:
            origin, destination = args.originate
            print(f"--- originating {origin} -> {destination} ---")
            print(esl.command(f"originate {origin} {destination}"))

        print("--- one event (blocking up to 5s) ---")
        esl.sock.settimeout(5)
        try:
            data = esl.fd.read(4096)
            print(data.decode("utf-8", errors="replace") if data else "(no event)")
        except socket.timeout:
            print("(no event within 5s)")
    finally:
        esl.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
