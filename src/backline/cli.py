from __future__ import annotations

import argparse
import logging
import os
import socket
import threading
import webbrowser

import uvicorn

from .config import Settings


def _lan_ip() -> str | None:
    """Best-effort local network address, without sending any packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # TEST-NET-1 is reserved for documentation, so this cannot reach a host;
        # connecting a UDP socket only selects the outbound interface.
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def main(argv: list[str] | None = None) -> None:
    settings = Settings.load()
    parser = argparse.ArgumentParser(prog="backline", description="Turn songs into backing tracks.")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument(
        "--lan",
        action="store_true",
        help="Listen on all interfaces so phones and other devices can connect",
    )
    parser.add_argument(
        "--ssl-certfile",
        default=os.environ.get("BACKLINE_SSL_CERTFILE"),
        help="TLS certificate (PEM). Required with --ssl-keyfile to serve HTTPS.",
    )
    parser.add_argument(
        "--ssl-keyfile",
        default=os.environ.get("BACKLINE_SSL_KEYFILE"),
        help="TLS private key (PEM). Required with --ssl-certfile to serve HTTPS.",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    parser.add_argument("--reload", action="store_true", help="Auto-reload (development)")
    parser.add_argument(
        "--allow-origin",
        action="append",
        metavar="ORIGIN",
        help="Allow an extra Songbook origin (repeatable); overrides BACKLINE_ALLOWED_ORIGINS when used",
    )
    args = parser.parse_args(argv)

    if bool(args.ssl_certfile) != bool(args.ssl_keyfile):
        parser.error("--ssl-certfile and --ssl-keyfile must be used together")
    if args.lan:
        args.host = "0.0.0.0"
    if args.allow_origin:
        origins = [
            origin.strip().rstrip("/")
            for origin in args.allow_origin
            if origin.strip()
        ]
        os.environ["BACKLINE_ALLOWED_ORIGINS"] = ",".join(origins)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    scheme = "https" if args.ssl_certfile else "http"
    local_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"{scheme}://{local_host}:{args.port}"

    if not args.no_browser and settings.open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    print(f"\n  Backline running at {url}")
    if args.host in ("0.0.0.0", "::"):
        lan_ip = _lan_ip()
        if lan_ip:
            print(f"  On your phone:    {scheme}://{lan_ip}:{args.port}")
        if not args.ssl_certfile:
            print("  Phone install needs HTTPS; see README → Use it on your phone.")
    print(f"  Data directory:   {settings.data_dir}\n")

    uvicorn.run(
        "backline.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
    )


if __name__ == "__main__":
    main()
