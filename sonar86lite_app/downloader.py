"""Saves audio from YouTube (or any link yt-dlp supports) into the library, one at a time."""
from __future__ import annotations

import re
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import tools

TITLE, LICENSE, SAVED = "SONAR86_TITLE:", "SONAR86_LICENSE:", "SONAR86_FILE:"


class Downloader:
    def __init__(self, folder: Path, temp: Path, on_saved: Callable[[], None]):
        self.folder = folder
        self.temp = temp
        self.on_saved = on_saved
        self.lock = threading.RLock()
        self.queue: list[dict] = []   # everything added since the start, in order
        self._working = False
        self._process: subprocess.Popen | None = None
        self._stopping = False

    def listing(self) -> list[dict]:
        with self.lock:
            return [dict(item) for item in self.queue]

    def add(self, text: str) -> list[str]:
        """Queues every link in `text`. Returns the words that weren't links."""
        not_links = []
        with self.lock:
            for word in text.split():
                try:
                    url = urlsplit(word)
                    is_link = url.scheme.lower() in ("http", "https") and bool(url.netloc)
                except ValueError:
                    is_link = False
                if not is_link:
                    not_links.append(word)
                elif not any(i["link"] == word and i["status"] not in ("saved", "failed") for i in self.queue):
                    self.queue.append({"id": uuid.uuid4().hex, "link": word, "title": None, "status": "waiting",
                                       "progress": 0.0, "file": None, "license": None, "message": None})
        self._start()
        return not_links

    def remove(self, id: str) -> None:
        """Only songs that haven't started downloading."""
        with self.lock:
            self.queue = [i for i in self.queue if not (i["id"] == id and i["status"] == "waiting")]

    def retry(self, id: str) -> None:
        with self.lock:
            for item in self.queue:
                if item["id"] == id and item["status"] == "failed":
                    item.update(status="waiting", message=None, progress=0.0)
        self._start()

    def clear_finished(self) -> None:
        with self.lock:
            self.queue = [i for i in self.queue if i["status"] not in ("saved", "failed")]

    def stop(self) -> None:
        with self.lock:
            self._stopping = True
            if self._process:
                self._process.terminate()

    def _start(self) -> None:
        with self.lock:
            if not self._working:
                self._working = True
                threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        while True:
            with self.lock:
                item = next((i for i in self.queue if i["status"] == "waiting"), None)
                if item is None or self._stopping:
                    self._working = False
                    return
                item.update(status="downloading", progress=0.0)
            try:
                self._download(item)
            except Exception as error:   # the queue must go on, whatever happened to this song
                item.update(status="failed", message=str(error) or "Something went wrong.")

    def _download(self, item: dict) -> None:
        ytdlp = tools.ytdlp_command()
        ffmpeg = tools.locate("ffmpeg")
        if not ytdlp or not ffmpeg:
            item.update(status="failed", message=tools.missing_message("ffmpeg" if ytdlp else "yt-dlp"))
            return
        self.folder.mkdir(parents=True, exist_ok=True)

        command = [
            *ytdlp,
            "-f", "bestaudio[ext=m4a]/bestaudio",   # prefer m4a so no re-encode is needed
            "-x", "--audio-format", "m4a",          # every browser plays m4a
            "--embed-metadata", "--embed-thumbnail",
            "--no-playlist",
            "--ffmpeg-location", ffmpeg,
            "--encoding", "utf-8",
            "--newline", "--progress",              # one progress line per update, even in quiet mode
            "--print", f"before_dl:{TITLE}%(title)s",
            "--print", f"before_dl:{LICENSE}%(license|)s",
            "--print", f"after_move:{SAVED}%(filepath)s",
            "-P", str(self.folder), "-P", f"temp:{self.temp}",   # the library only ever sees finished songs
            "-o", "%(title).200B.%(ext)s",
            "--", item["link"],                     # "--" so a link can never be read as an option
        ]
        with self.lock:
            if self._stopping:
                return
            process = self._process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", env=tools.environment(), **tools.NO_WINDOW)

        saved, license, error = None, None, "yt-dlp failed."
        assert process.stdout
        with process.stdout:
            for line in process.stdout:
                line = line.strip()
                if line.startswith("[download]"):
                    percent = re.search(r"(\d+(?:\.\d+)?)%", line)
                    if percent:
                        progress = float(percent.group(1)) / 100
                        item.update(status="processing" if progress >= 1 else "downloading", progress=progress)
                elif line.startswith(TITLE):
                    item["title"] = line[len(TITLE):].strip() or None
                elif line.startswith(LICENSE):
                    license = line[len(LICENSE):].strip() or None
                elif line.startswith(SAVED):
                    saved = Path(line[len(SAVED):]).name
                elif line.startswith("ERROR:"):
                    error = line[len("ERROR:"):].strip()
        status = process.wait()
        with self.lock:
            self._process = None

        if status == 0 and saved:
            self.on_saved()   # first, so the song is in the library once it's shown as saved
            item.update(status="saved", file=saved, license=license)
        else:
            item.update(status="failed", message=error)
