"""Command-line entry point for the VoIP Operations Portal.

Examples:
    python -m portal.run
    python -m portal.run --host 127.0.0.1 --port 8088 --start-lab
    python -m portal.run --token s3cret
"""

from __future__ import annotations

import argparse
import signal
import socket
import sys
import threading
import time
import webbrowser

from . import __version__, config
from .server import Portal, create_server


def _free_port(host: str, preferred: int) -> int:
    """Return preferred if bindable, otherwise the next free port."""
    for candidate in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, candidate))
            except OSError:
                continue
            return candidate
    return preferred


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voip-portal",
        description="Self-hosted VoIP operations portal (SIP flows, load, security, "
                    "PCAP, capture, FreeSWITCH/Kamailio debugging, HA testing).",
    )
    parser.add_argument("--host", default=None,
                        help="HTTP bind address (default: 127.0.0.1 from settings)")
    parser.add_argument("--port", type=int, default=None,
                        help="HTTP port (default: 8088 from settings)")
    parser.add_argument("--token", default=None,
                        help="Require X-Portal-Token / ?token= for every API call")
    parser.add_argument("--start-lab", action="store_true",
                        help="Start the built-in SIP registrar/UAS lab on startup")
    parser.add_argument("--no-lab", action="store_true",
                        help="Do not auto-start the lab even if configured")
    parser.add_argument("--start-ha-mocks", action="store_true",
                        help="Start the mock primary/standby HA targets on startup")
    parser.add_argument("--open", action="store_true",
                        help="Open the portal in the default browser")
    parser.add_argument("--find-port", action="store_true",
                        help="If the HTTP port is taken, try the next free port")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config.ensure_dirs()
    settings = config.load_settings()

    host = args.host or settings["portal"].get("host", "127.0.0.1")
    port = args.port or int(settings["portal"].get("port", 8088))
    if args.find_port:
        port = _free_port(host, port)

    portal = Portal(host=host, port=port, token=args.token)

    # Resolve "(0.0.0.0)" to a friendly display address.
    display_host = "127.0.0.1" if host in {"", "0.0.0.0", "::"} else host
    url = f"http://{display_host}:{portal.port}/"

    try:
        server = create_server(portal)
    except OSError as exc:
        print(f"[portal] cannot bind {host}:{portal.port}: {exc}", file=sys.stderr)
        print("[portal] try --port 8089 or --find-port", file=sys.stderr)
        return 2

    if args.start_lab and not args.no_lab:
        try:
            portal.lab.start()
            print(f"[portal] SIP lab listening on udp/tcp :{portal.lab.udp_port} "
                  f"(realm {portal.lab.realm})")
        except OSError as exc:
            print(f"[portal] SIP lab could not bind :{portal.lab.udp_port}: {exc}",
                  file=sys.stderr)
    if args.start_ha_mocks:
        try:
            portal.mocks.start()
            print(f"[portal] HA mock targets on udp :{portal.mocks.base_port} and "
                  f":{portal.mocks.base_port + 1}")
        except OSError as exc:
            print(f"[portal] HA mock targets could not bind: {exc}", file=sys.stderr)

    print(f"[portal] VoIP Operations Portal {__version__}")
    print(f"[portal] listening on {host}:{portal.port}  →  {url}")
    if portal.token:
        print("[portal] API token protection is ENABLED")
    else:
        print("[portal] API token protection is disabled (localhost-only use)")
    print("[portal] press Ctrl+C to stop")

    stop = threading.Event()

    def _shutdown(signum, frame):  # noqa: ANN001, ARG001
        if stop.is_set():
            return
        stop.set()
        print("\n[portal] shutting down…")
        threading.Thread(target=server.shutdown, daemon=True).start()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, _shutdown)
            except (OSError, ValueError):
                pass

    if args.open:
        threading.Thread(
            target=lambda: (time.sleep(0.6), webbrowser.open(url)), daemon=True
        ).start()

    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        pass
    finally:
        portal.capture.stop()
        portal.mocks.stop()
        portal.lab.stop()
        try:
            server.server_close()
        except OSError:
            pass
        print("[portal] stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
