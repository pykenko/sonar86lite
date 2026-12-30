"""Optional Discord Rich Presence: shows the song you're playing on your Discord profile.

Talks only to the Discord app on this computer, through its local socket (a named pipe on Windows).
"""
from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import threading
import time
import uuid

from . import tools


class NotRunning(Exception):
    pass


class Rejected(Exception):
    pass


class DiscordIPC:
    """Discord's local protocol: each frame is [opcode: UInt32 LE][length: UInt32 LE][JSON]."""

    def __init__(self) -> None:
        self._connection = None

    @property
    def connected(self) -> bool:
        return self._connection is not None

    @staticmethod
    def _paths() -> list[str]:
        if tools.WINDOWS:
            return [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]
        folders = [os.environ.get(v) for v in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")]
        folders += [tempfile.gettempdir(), "/tmp"]
        # Discord from Flatpak or Snap keeps its socket in a subfolder
        inside = ["", "app/com.discordapp.Discord", "snap.discord"]
        return [os.path.join(folder, sub, f"discord-ipc-{i}")
                for folder in dict.fromkeys(f for f in folders if f) for sub in inside for i in range(10)]

    def connect(self, application_id: str) -> None:
        for path in self._paths():
            try:
                if tools.WINDOWS:
                    self._connection = open(path, "r+b", buffering=0)
                else:
                    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    connection.settimeout(3)
                    try:
                        connection.connect(path)
                    except OSError:
                        connection.close()
                        raise
                    self._connection = connection
            except OSError:
                continue
            # Discord answers READY, or closes the connection if the ID is wrong
            opcode, reply = self.send(0, {"v": 1, "client_id": application_id})
            if opcode == 2:
                self.close()
                raise Rejected(reply.get("message") or "Discord rejected the Application ID")
            return
        raise NotRunning

    def send(self, opcode: int, message: dict) -> tuple[int, dict]:
        """Sends a frame and waits for the reply. Raises NotRunning if the connection is gone."""
        payload = json.dumps(message).encode()
        frame = struct.pack("<II", opcode, len(payload)) + payload
        try:
            if tools.WINDOWS:
                self._connection.write(frame)
            else:
                self._connection.sendall(frame)
            reply_opcode, length = struct.unpack("<II", self._read(8))
            reply = json.loads(self._read(length))
            return reply_opcode, reply if isinstance(reply, dict) else {}
        except (OSError, ValueError, AttributeError) as error:
            self.close()
            raise NotRunning from error

    def _read(self, count: int) -> bytes:
        data = b""
        while len(data) < count:
            left = count - len(data)
            chunk = self._connection.read(left) if tools.WINDOWS else self._connection.recv(left)
            if not chunk:
                raise OSError("Discord closed the connection")
            data += chunk
        return data

    def close(self) -> None:
        if self._connection:
            try:
                self._connection.close()
            except OSError:
                pass
        self._connection = None


class Presence:
    """Runs in its own thread, only while it's turned on."""
    # The page repeats what's playing every 15 s. If it stops, the tab was closed.
    # (Browsers may slow a hidden tab's timers down to once a minute.)
    FORGET_AFTER = 90

    def __init__(self) -> None:
        self.status, self.message = "off", ""
        self._wake = threading.Condition()
        self._run = 0             # changes at every start and stop, which ends the older thread
        self._changed = False
        self._playing: dict | None = None
        self._heard = 0.0

    def start(self, application_id: str) -> None:
        self.stop()
        application_id = application_id.strip()
        if not (application_id.isascii() and application_id.isdigit()):
            self.status = "failed"
            self.message = "The Application ID is a long number. Clear the field to use Sonar86's."
            return
        with self._wake:
            self.status, self.message = "starting", ""
            run = self._run
        threading.Thread(target=self._loop, args=(run, application_id), daemon=True).start()

    def stop(self) -> None:
        with self._wake:
            self._run += 1
            self.status, self.message = "off", ""
            self._wake.notify_all()

    def now_playing(self, song: dict | None) -> None:
        """`song` has title, artist, duration, position and artwork. None = paused or stopped."""
        with self._wake:
            self._heard = time.monotonic()
            if song:
                song = {**song, "start": time.time() - song["position"]}
            if not self._same(song, self._playing):
                self._playing, self._changed = song, True
                self._wake.notify_all()

    @staticmethod
    def _same(a: dict | None, b: dict | None) -> bool:
        if not a or not b:
            return a is b
        return (all(a[k] == b[k] for k in ("title", "artist", "duration", "artwork"))
                and abs(a["start"] - b["start"]) < 2)

    def _loop(self, run: int, application_id: str) -> None:
        discord = DiscordIPC()
        self._changed = True
        try:
            while True:
                with self._wake:
                    if self._playing and time.monotonic() - self._heard > self.FORGET_AFTER:
                        self._playing, self._changed = None, True
                    if not self._changed and run == self._run:
                        self._wake.wait(5)
                    if run != self._run:
                        return
                    if not self._changed and discord.connected:
                        continue
                    self._changed = False
                    playing = self._playing
                try:
                    if not discord.connected:
                        discord.connect(application_id)
                    _, reply = discord.send(1, {
                        "cmd": "SET_ACTIVITY",
                        "args": {"pid": os.getpid(), **({"activity": activity(playing)} if playing else {})},
                        "nonce": str(uuid.uuid4()),
                    })
                    if reply.get("evt") == "ERROR":
                        self._report(run, "failed", "Discord: " + (reply.get("data") or {}).get("message", "unknown error"))
                    else:
                        self._report(run, "connected")
                except NotRunning:
                    self._report(run, "waiting")   # Discord isn't open; tried again every few seconds
                except Rejected as error:
                    self._report(run, "failed", f"{error}. Check the Application ID.")
                    return
                time.sleep(1)   # Discord ignores apps that update too often
        finally:
            discord.close()   # which also clears the status in Discord

    def _report(self, run: int, status: str, message: str = "") -> None:
        with self._wake:
            if run == self._run:
                self.status, self.message = status, message


def activity(song: dict) -> dict:
    result: dict = {"type": 2, "details": fit(song["title"])}   # 2 = "Listening to"
    if song["artist"] and song["artist"] != "Unknown Artist":
        result["state"] = fit("by " + song["artist"])
    if song["duration"] > 0:
        result["timestamps"] = {"start": int(song["start"] * 1000),
                                "end": int((song["start"] + song["duration"]) * 1000)}
    if song["artwork"]:
        result["assets"] = {"large_image": song["artwork"], "large_text": fit(song["title"]),
                            "small_image": "logo", "small_text": "Sonar86"}
    else:
        result["assets"] = {"large_image": "logo", "large_text": "Sonar86"}
    return result


def fit(text: str) -> str:
    """Discord needs 2-128 characters."""
    return text[:128].ljust(2)
