"""Playlists, listening history and settings, each in a JSON file in the data folder.

playlists.json, history.json and Covers/ use the same format as the Mac app's.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .tools import UserError


def load_json(file: Path, fallback: Any) -> Any:
    try:
        value = json.loads(file.read_text(encoding="utf-8"))
        if isinstance(value, type(fallback)):
            return value
    except FileNotFoundError:
        return fallback
    except ValueError:
        pass
    # Damaged: set it aside instead of overwriting it at the next save
    os.replace(file, file.with_name(file.name + ".damaged"))
    print(f"{file} couldn't be read. It was kept as {file.name}.damaged.")
    return fallback


def write_file(file: Path, data: bytes) -> None:
    """Writes to a temporary file first, so a crash never leaves half a file."""
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_name(f".{file.name}.{uuid.uuid4().hex}")
    try:
        temp.write_bytes(data)
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)


def save_json(file: Path, value: Any, indent: int | None = None) -> None:
    write_file(file, json.dumps(value, ensure_ascii=False, indent=indent).encode("utf-8"))


class Playlists:
    def __init__(self, folder: Path):
        self.file = folder / "playlists.json"
        self.covers = folder / "Covers"
        self.lock = threading.RLock()
        self.items: list[dict] = [
            {"id": str(p["id"]), "name": str(p["name"]), "songs": [s for s in p["songs"] if isinstance(s, str)]}
            for p in load_json(self.file, [])
            if isinstance(p, dict) and p.get("id") and "name" in p and isinstance(p.get("songs"), list)
        ]

    def listing(self) -> list[dict]:
        """Every playlist, with its cover's version (None = no picture of its own)."""
        with self.lock:
            return [{**p, "songs": list(p["songs"]), "cover": self._cover_version(p["id"])} for p in self.items]

    def create(self, name: str, cover: bytes | None) -> str:
        with self.lock:
            playlist = {"id": str(uuid.uuid4()).upper(), "name": self._clean(name), "songs": []}
            if cover:
                write_file(self._cover_file(playlist["id"]), cover)
            self.items.append(playlist)
            self._save()
            return playlist["id"]

    def update(self, id: str, name: str, cover: bytes | None = None, remove_cover: bool = False) -> None:
        with self.lock:
            playlist = self._get(id)
            playlist["name"] = self._clean(name)
            if cover:
                write_file(self._cover_file(id), cover)
            elif remove_cover:
                self._cover_file(id).unlink(missing_ok=True)
            self._save()

    def delete(self, id: str) -> None:
        with self.lock:
            self.items.remove(self._get(id))
            self._cover_file(id).unlink(missing_ok=True)
            self._save()

    def add(self, id: str, songs: list[str]) -> None:
        with self.lock:
            current = self._get(id)["songs"]
            for song in songs:
                if song not in current:
                    current.append(song)
            self._save()

    def remove(self, id: str, songs: list[str]) -> None:
        with self.lock:
            playlist = self._get(id)
            playlist["songs"] = [s for s in playlist["songs"] if s not in songs]
            self._save()

    def reorder(self, id: str, visible: list[str]) -> None:
        """`visible` is the new order of the songs shown. Songs whose file is missing are
        hidden in the app; they stay in the playlist, at the end."""
        with self.lock:
            playlist = self._get(id)
            order = [s for s in dict.fromkeys(visible) if s in playlist["songs"]]
            playlist["songs"] = order + [s for s in playlist["songs"] if s not in order]
            self._save()

    def remove_everywhere(self, song: str) -> None:
        with self.lock:
            for playlist in self.items:
                playlist["songs"] = [s for s in playlist["songs"] if s != song]
            self._save()

    def rename_everywhere(self, old: str, new: str) -> None:
        if old == new:
            return
        with self.lock:
            for playlist in self.items:
                playlist["songs"] = [new if s == old else s for s in playlist["songs"]]
            self._save()

    def cover_file(self, id: str) -> Path | None:
        with self.lock:
            known = any(p["id"] == id for p in self.items)   # also keeps odd paths out
        file = self._cover_file(id) if known else None
        return file if file and file.is_file() else None

    @staticmethod
    def _clean(name: str) -> str:
        name = name.strip()
        if not name:
            raise UserError("The name can't be empty.")
        return name

    def _get(self, id: str) -> dict:
        for playlist in self.items:
            if playlist["id"] == id:
                return playlist
        raise UserError("That playlist doesn't exist any more.")

    def _cover_file(self, id: str) -> Path:
        return self.covers / f"{id}.jpg"

    def _cover_version(self, id: str) -> str | None:
        try:
            return str(self._cover_file(id).stat().st_mtime_ns)
        except OSError:
            return None

    def _save(self) -> None:
        save_json(self.file, self.items, indent=2)


class History:
    """Newest first."""
    LIMIT = 10_000   # keeps the file from growing forever (years of listening)

    def __init__(self, folder: Path):
        self.file = folder / "history.json"
        self.lock = threading.Lock()
        self.plays: list[dict] = [
            p for p in load_json(self.file, [])
            if isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("song", "title", "artist", "date"))
        ]

    def listing(self) -> list[dict]:
        with self.lock:
            return [dict(p) for p in self.plays]

    def record(self, track: dict) -> dict:
        play = {
            "id": str(uuid.uuid4()).upper(),
            "song": track["file"],
            # Kept so the history still reads well if the song is deleted later
            "title": track["title"],
            "artist": track["artist"],
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        with self.lock:
            self.plays.insert(0, play)
            del self.plays[self.LIMIT:]
            self._save()
        return play

    def rename_everywhere(self, old: str, new: str, title: str) -> None:
        with self.lock:
            for play in self.plays:
                if play["song"] == old:
                    play["song"], play["title"] = new, title
            self._save()

    def clear(self) -> None:
        with self.lock:
            self.plays.clear()
            self._save()

    def _save(self) -> None:
        save_json(self.file, self.plays)


class Settings:
    # Sonar86's own Discord application (the "Sonar86" in "Listening to Sonar86"). These IDs are public.
    DEFAULT_DISCORD_ID = "1584832057685577851"
    DEFAULTS = {
        "volume": 1.0,
        "shuffle": False,
        "repeatMode": "off",
        "acceptedCopyrightNotice": False,
        "discordEnabled": False,
        "discordApplicationID": DEFAULT_DISCORD_ID,
    }

    def __init__(self, folder: Path):
        self.file = folder / "settings.json"
        self.session_file = folder / "session.json"
        self.lock = threading.Lock()
        self.values = dict(self.DEFAULTS)
        self.values.update(self._valid(load_json(self.file, {})))
        self.session: dict = load_json(self.session_file, {})

    def update(self, changes: dict) -> None:
        with self.lock:
            self.values.update(self._valid(changes))
            save_json(self.file, self.values, indent=2)

    def save_session(self, changes: dict) -> None:
        """The full session, or just {current, position} while a song plays.
        An empty one means nothing is playing."""
        with self.lock:
            if set(changes) == {"current", "position"}:
                if self.session.get("current") != changes["current"]:
                    return   # from another tab, or from before the song changed
                changes = {**self.session, **changes}
            self.session = changes
            save_json(self.session_file, changes)

    @classmethod
    def _valid(cls, changes: dict) -> dict:
        valid = {}
        for key, value in changes.items():
            if key == "volume":
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    valid[key] = min(1.0, max(0.0, float(value)))
            elif key == "repeatMode":
                if value in ("off", "all", "one"):
                    valid[key] = value
            elif key in cls.DEFAULTS and type(value) is type(cls.DEFAULTS[key]):
                valid[key] = value
        return valid
