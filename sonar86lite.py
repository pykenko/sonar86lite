#!/usr/bin/env python3
"""Sonar86 Lite: your own music library, played in the browser.

Run it with:  python3 sonar86lite.py
Only needs Python 3.9+. ffmpeg and yt-dlp are used when they're installed (see README).
"""
import sys

if sys.version_info < (3, 9):
    sys.exit("Sonar86 Lite needs Python 3.9 or newer. You have " + sys.version.split()[0] + ".")

from sonar86lite_app.main import main  # noqa: E402

if __name__ == "__main__":
    main()
