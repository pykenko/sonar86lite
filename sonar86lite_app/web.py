"""The local web server: serves the page, the songs and a small JSON API.

Only reachable from this computer. Requests are checked so that other websites open in the
same browser can't use it either (see `_is_allowed`).
"""
from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import os
import re
import shutil
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import APP_NAME, tools
from .discord_presence import Presence
from .downloader import Downloader
from .library import Library
from .storage import History, Playlists, Settings
from .tools import UserError

WEB_FOLDER = Path(__file__).resolve().parent.parent / "web"
MAX_JSON = 32 << 20

CONTENT_TYPES = {   # not left to the system: Windows can have these wrong in its registry
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg",
    ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".aac": "audio/aac", ".wav": "audio/wav",
    ".flac": "audio/flac", ".aif": "audio/aiff", ".aiff": "audio/aiff", ".caf": "audio/x-caf",
}


class App:
    def __init__(self, music: Path, data: Path):
        self.data = data
        data.mkdir(parents=True, exist_ok=True)
        cache = data / "Cache"
        self.library = Library(music, cache)
        self.playlists = Playlists(data)
        self.history = History(data)
        self.settings = Settings(data)
        self.downloader = Downloader(music, cache / "Downloads", self.library.reload)
        self.presence = Presence()
        self.library.reload()
        self.apply_discord()

    def shut_down(self) -> None:
        self.downloader.stop()
        self.presence.stop()

    def apply_discord(self) -> None:
        values = self.settings.values
        if not values["discordApplicationID"].strip():   # empty means Sonar86's own
            self.settings.update({"discordApplicationID": Settings.DEFAULT_DISCORD_ID})
        if values["discordEnabled"]:
            self.presence.start(values["discordApplicationID"])
        else:
            self.presence.stop()

    # MARK: - API. Each returns something to send as JSON.

    def get_ping(self, _):
        return {"app": APP_NAME}

    def get_state(self, _):
        return {
            "tracks": self.library.listing(),
            "playlists": self.playlists.listing(),
            "settings": self.settings.values,
            "session": self.settings.session,
            "folder": str(self.library.folder),
            "fileManager": tools.FILE_MANAGER,
            "missing": {t: tools.missing_message(t) for t in ("ffmpeg", "yt-dlp") if not tools.available(t)},
        }

    def post_reload(self, _):
        self.library.reload()
        return self.get_state(_)

    def post_rename(self, body):
        old, title = text(body, "file"), " ".join(text(body, "title").split())
        new = self.library.rename(old, title)
        self.playlists.rename_everywhere(old, new)
        self.history.rename_everywhere(old, new, title)
        return {"file": new}

    def post_trash(self, body):
        file = text(body, "file")
        self.library.trash(file)
        self.playlists.remove_everywhere(file)
        return {}

    def post_reveal(self, body):
        tools.reveal(self.library.path(text(body, "file")))
        return {}

    def post_open_folder(self, _):
        tools.open_folder(self.library.folder)
        return {}

    def post_playlists(self, body):
        action, created = body.get("action"), None
        if action == "create":
            created = self.playlists.create(text(body, "name"), picture(body))
        elif action == "update":
            self.playlists.update(text(body, "id"), text(body, "name"), picture(body), body.get("removeCover") is True)
        elif action == "delete":
            self.playlists.delete(text(body, "id"))
        elif action == "add":
            self.playlists.add(text(body, "id"), [s for s in names(body) if s in self.library.tracks])
        elif action == "remove":
            self.playlists.remove(text(body, "id"), names(body))
        elif action == "reorder":
            self.playlists.reorder(text(body, "id"), names(body))
        else:
            raise UserError("Unknown action.")
        return {"playlists": self.playlists.listing(), "id": created}

    def get_history(self, _):
        return self.history.listing()

    def post_history(self, body):
        return self.history.record(self.library.get(text(body, "file")))

    def post_history_clear(self, _):
        self.history.clear()
        return {}

    def post_settings(self, body):
        self.settings.update(body)
        return {}

    def post_session(self, body):
        self.settings.save_session(body)
        return {}

    def get_downloads(self, _):
        return {"queue": self.downloader.listing()}

    def post_downloads(self, body):
        action, not_links = body.get("action"), []
        if action == "add":
            not_links = self.downloader.add(text(body, "links"))
        elif action == "remove":
            self.downloader.remove(text(body, "id"))
        elif action == "retry":
            self.downloader.retry(text(body, "id"))
        elif action == "clear":
            self.downloader.clear_finished()
        else:
            raise UserError("Unknown action.")
        return {"queue": self.downloader.listing(), "notLinks": not_links}

    def get_discord(self, _):
        values = self.settings.values
        return {"enabled": values["discordEnabled"], "applicationID": values["discordApplicationID"],
                "status": self.presence.status, "message": self.presence.message}

    def post_discord(self, body):
        self.settings.update({"discordEnabled": body.get("enabled"),
                              "discordApplicationID": body.get("applicationID")})
        self.apply_discord()
        return self.get_discord(body)

    def post_now_playing(self, body):
        if not body.get("file"):
            self.presence.now_playing(None)
            return {}
        track = self.library.get(text(body, "file"))
        video = track["youtubeID"]
        self.presence.now_playing({
            "title": track["title"], "artist": track["artist"],
            "duration": number(body, "duration"), "position": number(body, "position"),
            "artwork": f"https://i.ytimg.com/vi/{video}/mqdefault.jpg" if video else None,
        })
        return {}


def text(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise UserError(f"“{key}” is missing.")
    return value


def number(body: dict, key: str) -> float:
    value = body.get(key)
    return max(0.0, float(value)) if isinstance(value, (int, float)) else 0.0


def names(body: dict) -> list[str]:
    songs = body.get("songs")
    if not isinstance(songs, list):
        raise UserError("“songs” is missing.")
    return [s for s in songs if isinstance(s, str)]


def picture(body: dict) -> bytes | None:
    """A cover as base64 JPEG. (The page crops and shrinks it first.)"""
    if not body.get("cover"):
        return None
    try:
        data = base64.b64decode(text(body, "cover"), validate=True)
    except (binascii.Error, ValueError):
        data = b""
    if not data.startswith(b"\xff\xd8\xff"):
        raise UserError("That image couldn't be opened.")
    return data


def make_server(app: App, port: int) -> "Server":
    return Server(app, port)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows this option would let two programs share a port
    allow_reuse_address = os.name != "nt"

    def __init__(self, app: App, port: int):
        self.app = app
        super().__init__(("127.0.0.1", port), Handler)

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):   # the browser just hung up
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def log_message(self, *_):
        pass   # keep the terminal quiet

    def do_GET(self):
        self._handle("get")

    def do_POST(self):
        self._handle("post")

    def _is_allowed(self, method: str) -> bool:
        # The Host check stops websites that point their own domain at 127.0.0.1 (DNS rebinding).
        # The custom header can't be sent from another site without our permission, which we never give.
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"localhost:{port}", f"127.0.0.1:{port}"):
            return False
        return method == "get" or self.headers.get("X-Sonar86") == "1"

    def _handle(self, method: str) -> None:
        app = self.server.app
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)
        try:
            if not self._is_allowed(method):
                self.close_connection = True   # its body was not read
                self._send_json({"error": "Not allowed."}, 403)
            elif method == "post" and path == "/api/upload":
                self._upload(query)
            elif path.startswith("/api/"):
                name = path[len("/api/"):].replace("-", "_").replace("/", "_")
                action = getattr(app, f"{method}_{name}", None)
                body = self._read_json() if method == "post" else {}
                if action is None:
                    self._send_json({"error": "Not found."}, 404)
                else:
                    self._send_json(action(body))
            elif method == "get":
                self._serve(path, query)
            else:
                self.close_connection = True
                self._send_json({"error": "Not found."}, 404)
        except UserError as error:
            self._send_json({"error": str(error)}, 400)
        except ConnectionError:
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            self._send_json({"error": "Something went wrong. The terminal shows the details."}, 500)

    # MARK: - Reading requests

    def _length(self) -> int:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            raise UserError("The request has no length.")
        return length

    def _read_json(self) -> dict:
        length = self._length()
        if length > MAX_JSON:
            self.close_connection = True
            raise UserError("That's too large.")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise UserError("The request couldn't be read.")
        return body

    def _upload(self, query: dict) -> None:
        length = self._length()
        try:
            name = self.server.app.library.add(query.get("name", [""])[0], self.rfile, length)
        except UserError:
            self.close_connection = True   # part of the file may be unread
            raise
        self._send_json({"file": name})

    # MARK: - Sending

    def _headers(self, status: int, content_type: str, length: int, cache: bool = False, **extra: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable" if cache else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if self.close_connection:
            self.send_header("Connection", "close")
        for name, value in extra.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()

    def _send_json(self, value, status: int = 200) -> None:
        data = json.dumps(value).encode()
        self._headers(status, "application/json", len(data))
        self.wfile.write(data)

    def _serve(self, path: str, query: dict) -> None:
        app = self.server.app
        folder, _, name = unquote(path).lstrip("/").partition("/")
        file: Path | None = None
        cache = "v" in query   # these addresses change whenever the file does
        try:
            if folder == "audio":
                file, cache = app.library.playable_file(name), False
            elif folder == "art":
                size = query.get("size", ["96"])[0]
                file = app.library.art_file(name, int(size) if size.isdigit() else 96)
            elif folder == "cover":
                file = app.playlists.cover_file(name)
            elif not name:
                page = folder or "index.html"
                if re.fullmatch(r"[a-z0-9-]+\.(html|js|css|png)", page):
                    file = WEB_FOLDER / page
            source = open(file, "rb") if file else None
        except (UserError, FileNotFoundError):
            source = None
        if source is None or file is None:
            self._send_json({"error": "Not found."}, 404)
            return

        with source:
            size = os.fstat(source.fileno()).st_size
            kind = CONTENT_TYPES.get(file.suffix.lower()) or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            part = self._range(size)
            if part is None:
                self._headers(200, kind, size, cache, Accept_Ranges="bytes")
                shutil.copyfileobj(source, self.wfile, 1 << 16)
            elif part[0] >= size:
                self._headers(416, kind, 0, Content_Range=f"bytes */{size}")
            else:
                start, end = part
                self._headers(206, kind, end - start + 1, cache, Accept_Ranges="bytes",
                              Content_Range=f"bytes {start}-{end}/{size}")
                source.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = source.read(min(left, 1 << 16))
                    if not chunk:   # the file got shorter: the promised length can't be kept
                        self.close_connection = True
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

    def _range(self, size: int) -> tuple[int, int] | None:
        """The part of the file the browser asks for (that's how seeking works)."""
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
        if not match or match.group(0) == "bytes=-":
            return None
        first, last = match.groups()
        if not first:
            return max(0, size - int(last)) if int(last) else size, size - 1   # the last N bytes
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        return None if start < size and end < start else (start, end)
