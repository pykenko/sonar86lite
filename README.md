<div align="center">
<img src="web/logo.png" alt="Sonar86 logo" width="150">

# Sonar86 Lite

**Sonar86 for every computer: one Python script, played in your browser.**
</div>

The same player as the Mac app, Sonar86, but it runs on macOS, Windows and Linux. Your songs are ordinary audio files in a folder on your own computer. There is no account and no streaming.

## Start it

You need [Python](https://www.python.org/downloads/) 3.9 or newer. There is nothing to install with pip.

```sh
python3 sonar86lite.py        # macOS, Linux
py sonar86lite.py             # Windows
```

Your browser opens at <http://localhost:8686>. Keep the terminal open while you listen, and press `Ctrl+C` there to quit.

### Add your songs

Move or copy your audio files into the `music` folder, then click **Reload** on the Songs page. You can also drag files into the browser window.

### Recommended: ffmpeg and yt-dlp

Songs play without them, but **ffmpeg** is needed for artists, covers, renaming and AIFF/CAF files, and **both** are needed to save from YouTube.

| | |
|---|---|
| macOS | `brew install ffmpeg yt-dlp` |
| Windows | `winget install Gyan.FFmpeg yt-dlp.yt-dlp DenoLand.Deno` |
| Linux | your package manager for `ffmpeg`, then `pipx install yt-dlp` |

yt-dlp also needs [Deno](https://deno.com) for many YouTube videos (Homebrew installs it with yt-dlp).

## Features

- **Library**: m4a, mp3, aac, wav, aiff, flac and caf. Add songs with **+** or by dragging files in, search, rename (also inside the file), show in the file manager, move to the trash
- **Playback**: shuffle, repeat all / one, Up Next queue, Now Playing view, media keys. Picks up where you left off
- **Playlists**: cover pictures or an automatic 2×2 grid, reorder by dragging, play or shuffle
- **History**: Recently Played by day, and Most Played for all time, 30 or 7 days. A song counts after 30 seconds
- **Save from YouTube**: paste one or more links. Shows each video's license
- **Discord Rich Presence**: turn it on in Settings (bottom left)

Right-click a song or playlist (or use its **⋯** button) for more.

| Shortcut | Action |
|---|---|
| `Space` | Play / pause |
| `⌘`/`Ctrl` + `→` `←` | Next / previous song |
| `⌘`/`Ctrl` + `↑` `↓` | Volume |
| `⌘`/`Ctrl` + `,` | Settings |
| Double-click or `Enter` | Play the song |
| `Delete` in a playlist | Remove the selected songs from it |
| `Esc` | Close Now Playing |

## Options

```sh
python3 sonar86lite.py --music "/path/to/songs" --data "/path/to/data" --port 9000 --no-browser
```

| What | Default place |
|---|---|
| Songs | the `music` folder next to `sonar86lite.py` (Git ignores it) |
| Playlists, history, settings (macOS) | `~/Library/Application Support/Sonar86Lite` |
| (Windows) | `%APPDATA%\Sonar86Lite` |
| (Linux) | `~/.local/share/sonar86lite` |

## Bring your music over from the Mac app

Both use the same file formats. Run this in the `sonar86lite` folder. It copies everything and changes nothing in Sonar86. Do it before you make playlists in Lite, because it replaces them:

```sh
mkdir -p music ~/Library/Application\ Support/Sonar86Lite
cp -Rn ~/Music/Sonar86/ music/
cp -R ~/Library/Application\ Support/Sonar86/ ~/Library/Application\ Support/Sonar86Lite/
```

Don't point `--music` at the Mac app's own folder: renaming a song in one app would break the other's playlists.

## Differences from the Mac app

- Added files are **copied** into the library; browsers can't move them.
- AIFF, CAF and Apple Lossless songs get a FLAC copy in the data folder the first time they're played, because most browsers can't play them. The original isn't changed.
- Music stops when you close the tab. Only one tab plays at a time.

## Privacy

The server only accepts connections from your own computer, and refuses requests from other websites. Nothing is uploaded. If you turn on Discord, the song's title, artist and YouTube thumbnail address go to your Discord app.

## Troubleshooting

- **YouTube downloads suddenly fail**: update yt-dlp (`brew upgrade yt-dlp`, `winget upgrade yt-dlp.yt-dlp` or `pipx upgrade yt-dlp`).
- **"ffmpeg not found" right after installing it**: open a new terminal and start Sonar86 Lite again.
- **Discord shows nothing**: the desktop app must be open, with *Settings → Activity Privacy → Share your detected activities with others* on.

## Code

```
sonar86lite.py         start here
sonar86lite_app/       the server (Python standard library only)
  web.py               pages, songs and the JSON API
  library.py           reading, adding and renaming songs, covers
  downloader.py        the yt-dlp queue
  storage.py           playlists, history, settings
  discord_presence.py  Discord Rich Presence
  tools.py             finding ffmpeg and yt-dlp, trash, file manager
web/                   the page (plain HTML, CSS and JavaScript, no build step)
tests/                 python3 -m unittest discover tests
```

## Copyright

Only save content you have the right to download: your own uploads, Creative Commons videos, public domain music, or music whose creator allows it. You are responsible for what you save. Not affiliated with YouTube or Google.

MIT license, see [LICENSE](LICENSE).
