"""Command line: picks the folders and port, starts the server and opens the browser."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from . import APP_NAME, VERSION, tools
from .web import App, make_server

DEFAULT_PORT = 8686
PROJECT_FOLDER = Path(__file__).resolve().parent.parent   # where sonar86lite.py is


def default_data_folder() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Sonar86Lite"
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Sonar86Lite"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "sonar86lite"


def is_already_running(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=1) as reply:
            return json.load(reply).get("app") == APP_NAME
    except (OSError, ValueError, AttributeError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(prog="sonar86lite", description=f"{APP_NAME}: a music player in your browser.")
    parser.add_argument("--music", type=Path, default=PROJECT_FOLDER / "music",
                        help="folder with your songs (default: %(default)s)")
    parser.add_argument("--data", type=Path, default=default_data_folder(),
                        help="folder for playlists, history and settings (default: %(default)s)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="port to use (default: %(default)s)")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    options = parser.parse_args()

    if is_already_running(options.port):
        url = f"http://localhost:{options.port}/"
        print(f"{APP_NAME} is already running at {url}")
        if not options.no_browser:
            webbrowser.open(url)
        return

    app = App(options.music.expanduser().resolve(), options.data.expanduser().resolve())
    server = None
    for port in range(options.port, options.port + 10):
        try:
            server = make_server(app, port)
            break
        except OSError:
            continue   # taken by another program: try the next one
    if server is None:
        sys.exit(f"Ports {options.port}-{options.port + 9} are all in use. Choose another with --port.")

    url = f"http://localhost:{server.server_address[1]}/"
    print(f"{APP_NAME} is running at {url}")
    print(f"  Songs: {app.library.folder}")
    print(f"  Data:  {app.data}")
    for tool in ("ffmpeg", "yt-dlp"):
        if not tools.available(tool):
            print(f"  Note:  {tools.missing_message(tool)}")
    print("Keep this window open while you listen. Press Ctrl+C to quit.", flush=True)

    if not options.no_browser:
        threading.Timer(0.3, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")
    finally:
        app.shut_down()
        server.server_close()
