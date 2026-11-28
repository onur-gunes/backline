from __future__ import annotations

import argparse
import logging
import threading
import webbrowser

import uvicorn

from .config import Settings


def main(argv: list[str] | None = None) -> None:
    settings = Settings.load()
    parser = argparse.ArgumentParser(prog="backline", description="Turn songs into backing tracks.")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    parser.add_argument("--reload", action="store_true", help="Auto-reload (development)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    url = f"http://{args.host}:{args.port}"
    if not args.no_browser and settings.open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    print(f"\n  Backline running at {url}\n  Data directory: {settings.data_dir}\n")
    uvicorn.run(
        "backline.api:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
