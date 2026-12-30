"""Finding and running ffmpeg, ffprobe and yt-dlp, and the few things each system does differently."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"

# Homebrew, pipx and similar places that aren't always on PATH
EXTRA_FOLDERS = [] if WINDOWS else ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin")]
SEARCH_PATH = os.pathsep.join([os.environ.get("PATH", os.defpath), *EXTRA_FOLDERS])

# Keeps console windows from flashing up on Windows
NO_WINDOW = {"creationflags": 0x08000000} if WINDOWS else {}


class UserError(Exception):
    """A problem worth showing to the user as it is."""


def locate(tool: str) -> str | None:
    return shutil.which(tool, path=SEARCH_PATH)


def ytdlp_command() -> list[str] | None:
    """yt-dlp installed with pip for this Python, or the standalone program."""
    if importlib.util.find_spec("yt_dlp"):
        return [sys.executable, "-m", "yt_dlp"]
    program = locate("yt-dlp")
    return [program] if program else None


def available(tool: str) -> bool:
    if tool == "yt-dlp":
        return ytdlp_command() is not None
    return locate(tool) is not None


def missing_message(tool: str) -> str:
    if tool == "yt-dlp":
        return "yt-dlp not found. Install it with: " + ("brew install yt-dlp" if MACOS else "pip install -U yt-dlp")
    if MACOS:
        how = "brew install ffmpeg"
    elif WINDOWS:
        how = "winget install Gyan.FFmpeg  (then restart Sonar86 Lite)"
    else:
        how = "your package manager, e.g. sudo apt install ffmpeg"
    return f"{tool} not found. Install it with: {how}"


def environment() -> dict[str, str]:
    return {**os.environ, "PATH": SEARCH_PATH, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


def run(command: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Runs a program and collects its output. Never shares our input (ffmpeg would wait on it)."""
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          env=environment(), **NO_WINDOW)


def last_line(output: bytes, fallback: str) -> str:
    lines = output.decode("utf-8", "replace").strip().splitlines()
    return lines[-1] if lines else fallback


# MARK: - File manager

FILE_MANAGER = "Finder" if MACOS else "Explorer" if WINDOWS else "Folder"


def open_folder(folder: Path) -> None:
    if WINDOWS:
        os.startfile(folder)   # type: ignore[attr-defined]
    else:
        _launch(["open" if MACOS else "xdg-open", str(folder)])


def reveal(file: Path) -> None:
    if MACOS:
        _launch(["open", "-R", str(file)])
    elif WINDOWS:
        # Explorer wants exactly this quoting, which a list of arguments doesn't produce.
        # File names can't contain quotes on Windows, and no shell is involved.
        subprocess.Popen(f'explorer /select,"{file}"')
    else:
        _launch(["xdg-open", str(file.parent)])


def _launch(command: list[str]) -> None:
    try:
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        raise UserError(f"Couldn't open the file manager: {error}") from error


# MARK: - Trash

def move_to_trash(file: Path) -> None:
    """Moves a file to the system's trash. Raises instead of ever deleting it for good."""
    try:
        if MACOS:
            _trash_macos(file)
        elif WINDOWS:
            _trash_windows(file)
        else:
            _trash_linux(file)
    except (OSError, subprocess.SubprocessError) as error:
        raise UserError(f"Couldn't move the song to the trash: {error}") from error
    if file.exists():
        raise UserError("Couldn't move the song to the trash.")


def _trash_macos(file: Path) -> None:
    if os.path.exists("/usr/bin/trash"):   # part of recent macOS versions
        if run(["/usr/bin/trash", str(file)], timeout=30).returncode == 0:
            return
    script = ("on run argv\n"
              "tell application \"Finder\" to delete (POSIX file (item 1 of argv) as alias)\n"
              "end run")
    result = run(["osascript", "-e", script, str(file)], timeout=60)
    if result.returncode != 0:
        raise OSError(last_line(result.stderr, "Finder refused"))


def _trash_windows(file: Path) -> None:
    script = ("Add-Type -AssemblyName Microsoft.VisualBasic; "
              "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($env:SONAR86_FILE, "
              "'OnlyErrorDialogs', 'SendToRecycleBin')")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                            env={**os.environ, "SONAR86_FILE": str(file)}, **NO_WINDOW)
    if result.returncode != 0:
        raise OSError(last_line(result.stderr, "Windows refused"))


def _trash_linux(file: Path) -> None:
    gio = locate("gio")
    if gio and run([gio, "trash", str(file)], timeout=30).returncode == 0:
        return
    # The freedesktop.org trash, by hand
    trash = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "Trash"
    (trash / "files").mkdir(parents=True, exist_ok=True)
    (trash / "info").mkdir(parents=True, exist_ok=True)
    name, number = file.name, 2
    while (trash / "files" / name).exists() or (trash / "info" / f"{name}.trashinfo").exists():
        name = f"{file.stem} {number}{file.suffix}"
        number += 1
    info = trash / "info" / f"{name}.trashinfo"
    info.write_text(f"[Trash Info]\nPath={urllib.parse.quote(str(file))}\n"
                    f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
    try:
        shutil.move(str(file), str(trash / "files" / name))
    except OSError:
        info.unlink(missing_ok=True)
        raise
