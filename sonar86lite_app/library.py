"""The songs in the music folder: reading their details, cover art, adding, renaming and removing."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from . import tools
from .storage import load_json, save_json
from .tools import UserError

AUDIO_EXTENSIONS = {"m4a", "mp3", "aac", "wav", "aif", "aiff", "flac", "caf"}
# Most browsers can't play these, so they get a lossless FLAC copy (made once, kept in the cache)
CONVERTED_EXTENSIONS = {"aif", "aiff", "caf"}
CONVERTED_CODECS = {"alac"}
ART_SIZES = (96, 400, 800)

YOUTUBE_LINK = re.compile(r"(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})")


def extension(name: str) -> str:
    return os.path.splitext(name)[1][1:].lower()


class Library:
    def __init__(self, folder: Path, cache: Path):
        self.folder = folder
        self.cache = cache
        self.index_file = cache / "library.json"
        self.lock = threading.RLock()          # one change to the library at a time
        self.tracks: dict[str, dict] = {}      # by file name
        # Songs already read, with the file's date and size. Unchanged files aren't read again.
        self.known: dict[str, dict] = load_json(self.index_file, {})
        self._file_locks: dict[str, threading.Lock] = {}
        self._file_locks_guard = threading.Lock()
        self._workers = threading.BoundedSemaphore(4)   # ffmpeg processes for art and conversions
        folder.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)

    # MARK: - Reading

    def reload(self) -> None:
        with self.lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            tracks: dict[str, dict] = {}
            to_read: list[tuple[str, str]] = []
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    name = entry.name
                    if name.startswith(".") or extension(name) not in AUDIO_EXTENSIONS or not entry.is_file():
                        continue
                    try:
                        name.encode("utf-8")
                    except UnicodeEncodeError:
                        continue   # a broken file name that no browser could ask for
                    # Not entry.stat(): on Windows it can be out of date
                    info = os.stat(entry.path)
                    version = f"{info.st_mtime_ns}-{info.st_size}"
                    known = self.known.get(name)
                    if known and known.get("version") == version:
                        tracks[name] = known
                    else:
                        to_read.append((name, version))

            if to_read:
                with ThreadPoolExecutor(8) as pool:
                    for track in pool.map(lambda item: self._read(*item), to_read):
                        tracks[track["file"]] = track

            self.tracks = tracks
            # Without ffprobe the details are only guesses: read them again next time
            known = {name: t for name, t in tracks.items() if t["read"]}
            if known != self.known:
                self.known = known
                save_json(self.index_file, known)
            self._clean_cache()

    def _read(self, name: str, version: str) -> dict:
        track = {
            "file": name, "version": version, "read": False,
            "title": os.path.splitext(name)[0], "artist": "Unknown Artist",
            "duration": 0.0, "art": False, "codec": "", "youtubeID": None,
        }
        ffprobe = tools.locate("ffprobe")
        if not ffprobe:
            return track
        try:
            result = tools.run([ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json",
                                self._input(self.folder / name)], timeout=30)
            info = json.loads(result.stdout or b"{}")
        except (OSError, ValueError, subprocess.SubprocessError):
            return track
        track["read"] = True

        tags: dict[str, str] = {}
        for stream in info.get("streams", []):
            if stream.get("codec_type") == "audio" and not track["codec"]:
                track["codec"] = stream.get("codec_name", "")
                tags.update({k.lower(): v for k, v in stream.get("tags", {}).items()})
            elif stream.get("codec_type") == "video":
                track["art"] = True
        details = info.get("format", {})
        tags.update({k.lower(): v for k, v in details.get("tags", {}).items()})

        track["title"] = tags.get("title", "").strip() or track["title"]
        track["artist"] = tags.get("artist", "").strip() or track["artist"]
        try:
            track["duration"] = float(details.get("duration", 0))
        except ValueError:
            pass
        # yt-dlp stores the video's link in the comment. (The description can mention other videos.)
        match = YOUTUBE_LINK.search(tags.get("comment", ""))
        track["youtubeID"] = match.group(1) if match else None
        return track

    def listing(self) -> list[dict]:
        keys = ("file", "version", "title", "artist", "duration", "art")
        return [{key: track[key] for key in keys} for track in self.tracks.values()]

    def get(self, name: str) -> dict:
        """Only names that are in the library get through, so no path can lead outside the folder."""
        track = self.tracks.get(name)
        if track is None:
            raise UserError("That song isn't in the library any more.")
        return track

    def path(self, name: str) -> Path:
        return self.folder / self.get(name)["file"]

    # MARK: - What the browser loads

    def playable_file(self, name: str) -> Path:
        """The song itself, or a FLAC copy if browsers can't play its format."""
        track = self.get(name)
        original = self.folder / name
        if extension(name) not in CONVERTED_EXTENSIONS and track["codec"] not in CONVERTED_CODECS:
            return original
        if not tools.locate("ffmpeg"):
            return original   # Safari can play some of these itself
        return self._cached(track, "audio.flac", ["-map", "0:a:0", "-c:a", "flac"], timeout=600)

    def art_file(self, name: str, size: int) -> Path:
        """The cover, cropped to a square and shrunk to about the size it's shown at."""
        track = self.get(name)
        if not track["art"]:
            raise UserError("This song has no cover.")
        size = next((s for s in ART_SIZES if s >= size), ART_SIZES[-1])
        return self._cached(track, f"{size}.jpg", [
            "-map", "0:v:0", "-frames:v", "1",
            "-vf", f"crop='min(iw,ih)':'min(iw,ih)',scale='min({size},iw)':-1", "-q:v", "3",
        ], timeout=60)

    @staticmethod
    def _cache_key(track: dict) -> str:
        return hashlib.sha256(f"{track['file']}\n{track['version']}".encode()).hexdigest()[:32]

    @staticmethod
    def _input(path: Path) -> str:
        return "file:" + str(path)   # so a name can't be read as an option or another protocol

    def _cached(self, track: dict, suffix: str, arguments: list[str], timeout: float) -> Path:
        target = self.cache / f"{self._cache_key(track)}-{suffix}"
        if target.is_file():
            return target
        ffmpeg = tools.locate("ffmpeg")
        if not ffmpeg:
            raise UserError(tools.missing_message("ffmpeg"))
        with self._file_locks_guard:
            lock = self._file_locks.setdefault(target.name, threading.Lock())
        with lock, self._workers:
            if target.is_file():   # another request just made it
                return target
            temp = target.with_name(f"{target.stem}.part{target.suffix}")
            try:
                result = tools.run([ffmpeg, "-nostdin", "-y", "-loglevel", "error",
                                    "-i", self._input(self.folder / track["file"]), *arguments,
                                    self._input(temp)], timeout)
                if result.returncode != 0:
                    raise UserError(tools.last_line(result.stderr, "ffmpeg couldn't read this file."))
                os.replace(temp, target)
            except subprocess.TimeoutExpired as error:
                raise UserError("Converting this song took too long.") from error
            finally:
                temp.unlink(missing_ok=True)
        return target

    def _clean_cache(self) -> None:
        """Removes covers and copies of songs that were changed or removed."""
        keys = {self._cache_key(track) for track in self.tracks.values()}
        for file in self.cache.iterdir():
            key, dash, _ = file.name.partition("-")
            if dash and len(key) == 32 and key not in keys:
                try:
                    file.unlink()
                except OSError:
                    pass   # still being played (Windows): next time

    # MARK: - Changing

    def add(self, name: str, source: BinaryIO, length: int) -> str:
        """Saves an uploaded song. The caller reloads the library afterwards."""
        name = os.path.basename(name.replace("\\", "/"))
        ext = extension(name)
        if ext not in AUDIO_EXTENSIONS:
            raise UserError("not a supported audio file")
        # Hidden while it's incomplete, so a reload never picks it up
        temp = self.folder / f".upload-{uuid.uuid4().hex}.{ext}"
        try:
            with open(temp, "wb") as output:
                while length > 0:
                    chunk = source.read(min(length, 1 << 20))
                    if not chunk:
                        raise UserError("the upload was interrupted")
                    output.write(chunk)
                    length -= len(chunk)
            with self.lock:
                target = self._available(self.safe_name(os.path.splitext(name)[0]), ext)
                os.replace(temp, target)
            return target.name
        except OSError as error:
            raise UserError(error.strerror or str(error)) from error
        finally:
            temp.unlink(missing_ok=True)

    def rename(self, name: str, title: str) -> str:
        """Writes the new title into the file (no re-encoding) and renames the file to match."""
        title = " ".join(title.split())
        if not title:
            raise UserError("The name can't be empty.")
        ffmpeg = tools.locate("ffmpeg")
        if not ffmpeg:
            raise UserError("Renaming needs ffmpeg. " + tools.missing_message("ffmpeg"))

        with self.lock:
            source = self.path(name)
            stem, dot_ext = os.path.splitext(name)
            temp = self.folder / f".rename-{uuid.uuid4().hex}{dot_ext}"
            command = [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", self._input(source),
                       "-map", "0:a", "-map", "0:v?", "-c", "copy",   # audio + cover art, no re-encode
                       "-map_metadata", "0", "-metadata", f"title={title}"]
            if extension(name) in ("aif", "aiff", "aac"):
                command += ["-write_id3v2", "1"]   # these formats need ID3 for tags and covers
            try:
                result = tools.run([*command, self._input(temp)], timeout=60)
                if result.returncode != 0:
                    raise UserError(tools.last_line(result.stderr, "ffmpeg couldn't update the file."))
                self._replace(temp, source)

                safe = self.safe_name(title)
                target = source
                if safe.lower() != stem.lower():
                    target = self._available(safe, dot_ext[1:])
                    self._replace(source, target)
                elif safe != stem:
                    # Only the capitalisation changed: go through a temporary name (many disks ignore case)
                    target = self.folder / (safe + dot_ext)
                    self._replace(source, temp)
                    self._replace(temp, target)
            except subprocess.TimeoutExpired as error:
                raise UserError("Renaming took too long and was stopped. Please try again.") from error
            except OSError as error:
                raise UserError(f"Couldn't rename the file: {error.strerror or error}") from error
            finally:
                temp.unlink(missing_ok=True)
            self.reload()
            return target.name

    def trash(self, name: str) -> None:
        with self.lock:
            tools.move_to_trash(self.path(name))
            self.reload()

    @staticmethod
    def _replace(source: Path, target: Path) -> None:
        """os.replace, but waits a moment on Windows if the browser is still loading the file."""
        for attempt in range(20):
            try:
                os.replace(source, target)
                return
            except PermissionError:
                if not tools.WINDOWS or attempt == 19:
                    raise
                time.sleep(0.15)

    def _available(self, name: str, ext: str) -> Path:
        """"Song.mp3", or "Song 2.mp3", "Song 3.mp3"… if that name is taken."""
        candidate, number = self.folder / f"{name}.{ext}", 2
        while candidate.exists():
            candidate = self.folder / f"{name} {number}.{ext}"
            number += 1
        return candidate

    @staticmethod
    def safe_name(title: str) -> str:
        """Makes a title safe to use as a file name."""
        name = re.sub(r"[/\\:]", "-", title)
        name = re.sub(r"[\x00-\x1f]", "", name)
        if tools.WINDOWS:
            name = re.sub(r'[<>"|?*]', "", name).rstrip(". ")
            if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
                name = "_" + name
        name = name.strip().lstrip(".")
        # Most systems allow 255 bytes; leave room for " 2" and the extension
        name = name.encode("utf-8", "ignore")[:200].decode("utf-8", "ignore").strip()
        return name or "Untitled"
