"""Run with:  python3 -m unittest discover tests     (from the project folder; uses temporary folders only)"""
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sonar86lite_app import downloader, tools  # noqa: E402
from sonar86lite_app.library import Library  # noqa: E402
from sonar86lite_app.web import App, make_server  # noqa: E402

HAS_FFMPEG = bool(tools.locate("ffmpeg") and tools.locate("ffprobe"))


def make_song(file: Path, title="Tone", artist="Tester", cover=False, comment="", extra=()):
    ffmpeg = [tools.locate("ffmpeg"), "-y", "-loglevel", "error"]
    command = [*ffmpeg, "-f", "lavfi", "-i", "sine=duration=2"]
    if cover:
        picture = file.with_name(".cover.jpg")
        subprocess.run([*ffmpeg, "-f", "lavfi", "-i", "color=red:size=320x180", "-frames:v", "1", str(picture)], check=True)
        command += ["-i", str(picture), "-map", "0", "-map", "1", "-c:v", "copy", "-disposition:v", "attached_pic"]
    if file.suffix == ".aiff":
        command += ["-write_id3v2", "1"]
    command += ["-metadata", f"title={title}", "-metadata", f"artist={artist}", "-metadata", f"comment={comment}"]
    subprocess.run([*command, *extra, str(file)], check=True, stdin=subprocess.DEVNULL)


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.music = self.root / "music"
        self.music.mkdir()
        self.start()

    def start(self):
        self.app = App(self.music, self.root / "data")
        self.server = make_server(self.app, 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.app.shut_down)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            connection.request(method, path, body, headers or {})
            reply = connection.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            connection.close()

    def post(self, path, body=None, expect=200):
        status, _, data = self.request("POST", "/api/" + path, json.dumps(body or {}), {"X-Sonar86": "1"})
        self.assertEqual(status, expect, data)
        return json.loads(data)

    def get(self, path):
        status, _, data = self.request("GET", "/api/" + path)
        self.assertEqual(status, 200, data)
        return json.loads(data)

    def upload(self, name, data=b"not really audio", expect=200):
        status, _, reply = self.request("POST", "/api/upload?name=" + quote(name), data, {"X-Sonar86": "1"})
        self.assertEqual(status, expect, reply)
        return json.loads(reply)


class Basics(ServerTest):
    def test_other_websites_are_kept_out(self):
        self.assertEqual(self.request("GET", "/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/history/clear", "{}")[0], 403)
        self.assertEqual(self.request("GET", "/", headers={"Host": f"localhost:{self.port}"})[0], 200)

    def test_only_library_files_are_served(self):
        (self.root / "secret.mp3").write_bytes(b"secret")
        for path in ("/audio/..%2Fsecret.mp3", "/audio/../secret.mp3", "/..%2Fsonar86lite.py", "/cover/..%2F..%2Fx", "/style.css%00"):
            self.assertEqual(self.request("GET", path)[0], 404, path)

    def test_upload_keeps_both_songs_and_rejects_others(self):
        self.assertEqual(self.upload("Löve / it.mp3")["file"], "it.mp3")
        self.assertEqual(self.upload("Song.mp3")["file"], "Song.mp3")
        self.assertEqual(self.upload("Song.mp3")["file"], "Song 2.mp3")
        self.assertIn("not a supported", self.upload("virus.exe", expect=400)["error"])
        self.assertEqual(len(self.post("reload")["tracks"]), 3)
        self.assertEqual([p for p in self.music.iterdir() if p.name.startswith(".")], [])

    def test_ranges(self):
        self.upload("Song.mp3", b"0123456789")
        self.post("reload")
        for asked, status, body in [("bytes=2-4", 206, b"234"), ("bytes=7-", 206, b"789"), ("bytes=-3", 206, b"789"),
                                    ("bytes=8-99", 206, b"89"), ("bytes=10-", 416, b""), ("nonsense", 200, b"0123456789")]:
            reply = self.request("GET", "/audio/Song.mp3", headers={"Range": asked})
            self.assertEqual((reply[0], reply[2]), (status, body), asked)

    def test_playlists(self):
        for name in "abc":
            self.upload(name + ".mp3")
        self.post("reload")
        cover = "/9j/4AAQSkZJRg=="
        id = self.post("playlists", {"action": "create", "name": " Mix ", "cover": cover})["id"]
        self.post("playlists", {"action": "add", "id": id, "songs": ["a.mp3", "b.mp3", "c.mp3", "a.mp3", "nope.mp3"]})
        # b's file disappears: it's hidden, but keeps its place in the playlist
        result = self.post("playlists", {"action": "reorder", "id": id, "songs": ["c.mp3", "a.mp3"]})
        self.assertEqual(result["playlists"][0]["songs"], ["c.mp3", "a.mp3", "b.mp3"])
        self.assertEqual(result["playlists"][0]["name"], "Mix")
        self.assertEqual(self.request("GET", f"/cover/{id}")[0], 200)
        self.post("playlists", {"action": "update", "id": id, "name": "New", "removeCover": True})
        self.assertEqual(self.request("GET", f"/cover/{id}")[0], 404)
        self.post("playlists", {"action": "update", "id": id, "name": "  "}, expect=400)
        self.post("playlists", {"action": "remove", "id": id, "songs": ["a.mp3"]})
        self.start()   # everything is still there after a restart
        self.assertEqual(self.get("state")["playlists"][0], {"id": id, "name": "New", "songs": ["c.mp3", "b.mp3"], "cover": None})
        self.assertEqual(self.post("playlists", {"action": "delete", "id": id})["playlists"], [])

    def test_history_settings_and_session(self):
        self.upload("a.mp3")
        self.post("reload")
        self.post("history", {"file": "a.mp3"})
        self.assertEqual(self.get("history")[0]["title"], "a")
        self.post("history", {"file": "gone.mp3"}, expect=400)
        self.post("settings", {"volume": 7, "repeatMode": "weird", "shuffle": True, "other": 1})
        self.post("session", {"queue": ["a.mp3"], "current": "a.mp3", "position": 1})
        self.post("session", {"current": "a.mp3", "position": 5})
        self.post("session", {"current": "other.mp3", "position": 9})   # another tab
        self.start()
        state = self.get("state")
        self.assertEqual((state["settings"]["volume"], state["settings"]["repeatMode"], state["settings"]["shuffle"]), (1.0, "off", True))
        self.assertNotIn("other", state["settings"])
        self.assertEqual(state["session"], {"queue": ["a.mp3"], "current": "a.mp3", "position": 5})
        self.post("history/clear")
        self.assertEqual(self.get("history"), [])

    def test_damaged_files_are_kept(self):
        (self.root / "data" / "playlists.json").write_text("{oops")
        self.start()
        self.assertEqual(self.get("state")["playlists"], [])
        self.assertEqual((self.root / "data" / "playlists.json.damaged").read_text(), "{oops")

    def test_trash_never_deletes_when_it_fails(self):
        self.upload("a.mp3")
        self.post("reload")
        id = self.post("playlists", {"action": "create", "name": "Mix"})["id"]
        self.post("playlists", {"action": "add", "id": id, "songs": ["a.mp3"]})
        with mock.patch.object(tools, "_trash_macos", side_effect=OSError("no")), \
                mock.patch.object(tools, "_trash_windows", side_effect=OSError("no")), \
                mock.patch.object(tools, "_trash_linux", side_effect=OSError("no")):
            self.post("trash", {"file": "a.mp3"}, expect=400)
        self.assertTrue((self.music / "a.mp3").exists())
        self.assertEqual(self.get("state")["playlists"][0]["songs"], ["a.mp3"])

    def test_linux_trash(self):
        song = self.music / "a b.mp3"
        song.write_bytes(b"x")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "share")}), \
                mock.patch.object(tools, "locate", return_value=None):
            tools._trash_linux(song)
        self.assertFalse(song.exists())
        self.assertTrue((self.root / "share/Trash/files/a b.mp3").exists())
        self.assertIn("a%20b.mp3", (self.root / "share/Trash/info/a b.mp3.trashinfo").read_text())

    def test_file_names(self):
        self.assertEqual(Library.safe_name("AC/DC: Live"), "AC-DC- Live")
        self.assertEqual(Library.safe_name("..."), "Untitled")
        self.assertLessEqual(len(Library.safe_name("é" * 300).encode()), 200)
        with mock.patch.object(tools, "WINDOWS", True):
            self.assertEqual(Library.safe_name('What? "Yes". '), "What Yes")
            self.assertEqual(Library.safe_name("CON"), "_CON")


@unittest.skipUnless(HAS_FFMPEG, "needs ffmpeg")
class WithFFmpeg(ServerTest):
    def test_every_format_is_read_renamed_and_playable(self):
        for ext in ("m4a", "mp3", "wav", "aiff", "flac", "caf", "aac"):
            make_song(self.music / f"song.{ext}", cover=ext in ("m4a", "mp3", "flac"))
        make_song(self.music / "apple.m4a", extra=["-c:a", "alac"])
        tracks = {t["file"]: t for t in self.post("reload")["tracks"]}
        self.assertEqual(len(tracks), 8)
        for name, track in tracks.items():
            with self.subTest(name):
                self.assertAlmostEqual(track["duration"], 2, delta=.3)
                if not name.endswith(".aac"):   # raw AAC has no tags
                    self.assertEqual((track["title"], track["artist"]), ("Tone", "Tester"))
                status, headers, data = self.request("GET", "/audio/" + name)
                self.assertEqual(status, 200)
                if name in ("song.aiff", "song.caf", "apple.m4a"):
                    self.assertEqual((headers["Content-Type"], data[:4]), ("audio/flac", b"fLaC"))
                self.assertEqual(self.request("GET", f"/art/{name}?size=96")[0], 200 if track["art"] else 404)

                new = self.post("rename", {"file": name, "title": f"New {name}: ünï"})["file"]
                after = {t["file"]: t for t in self.get("state")["tracks"]}[new]
                self.assertNotIn(name, os.listdir(self.music))
                self.assertEqual(after["art"], track["art"])
                self.assertAlmostEqual(after["duration"], track["duration"], delta=.1)
                if not name.endswith(".aac"):
                    self.assertEqual((after["title"], after["artist"]), (f"New {name}: ünï", "Tester"))

    def test_rename_follows_everywhere_and_handles_case(self):
        make_song(self.music / "tone.m4a")
        make_song(self.music / "taken.m4a")
        self.post("reload")
        id = self.post("playlists", {"action": "create", "name": "Mix"})["id"]
        self.post("playlists", {"action": "add", "id": id, "songs": ["tone.m4a"]})
        self.post("history", {"file": "tone.m4a"})
        self.assertEqual(self.post("rename", {"file": "tone.m4a", "title": "TONE"})["file"], "TONE.m4a")
        self.assertIn("TONE.m4a", os.listdir(self.music))
        self.assertEqual(self.post("rename", {"file": "TONE.m4a", "title": "Taken"})["file"], "Taken 2.m4a"
                         if (self.music / "TAKEN.m4a").exists() else "Taken.m4a")
        new = self.get("history")[0]
        self.assertEqual(new["title"], "Taken")
        self.assertEqual(self.get("state")["playlists"][0]["songs"], [new["song"]])

    def test_youtube_link_and_chapters_survive_a_rename(self):
        chapters = self.root / "chapters.txt"
        chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=1\ntitle=One\n")
        make_song(self.music / "plain.m4a", comment="https://www.youtube.com/watch?v=abcdefghijk")
        subprocess.run([tools.locate("ffmpeg"), "-loglevel", "error", "-i", str(self.music / "plain.m4a"), "-i", str(chapters),
                        "-map_metadata", "0", "-map_chapters", "1", "-c", "copy", str(self.music / "video.m4a")], check=True)
        self.post("reload")
        new = self.post("rename", {"file": "video.m4a", "title": "Renamed"})["file"]
        self.assertEqual(self.app.library.get(new)["youtubeID"], "abcdefghijk")


FAKE_YTDLP = '''
import sys, pathlib
args = sys.argv[1:]
link = args[-1]
if "bad" in link:
    print("ERROR: Video unavailable", file=sys.stderr); sys.exit(1)
print("SONAR86_TITLE:Söng"); print("SONAR86_LICENSE:Creative Commons Attribution license (reuse allowed)")
print("[download]  42.0% of 3MiB"); print("[download] 100% of 3MiB")
file = pathlib.Path(args[args.index("-P") + 1]) / "Söng.m4a"
file.write_bytes(b"x"); print("SONAR86_FILE:" + str(file))
'''


class Downloads(ServerTest):
    def test_queue(self):
        script = self.root / "fake.py"
        script.write_text(FAKE_YTDLP, encoding="utf-8")
        with mock.patch.object(downloader.tools, "ytdlp_command", return_value=[sys.executable, str(script)]), \
                mock.patch.object(downloader.tools, "locate", side_effect=lambda tool: "ffmpeg" if tool == "ffmpeg" else None):
            reply = self.post("downloads", {"action": "add", "links": "https://x.test/good\nhello https://x.test/bad file:///etc/passwd"})
            self.assertEqual(reply["notLinks"], ["hello", "file:///etc/passwd"])
            for _ in range(100):
                queue = self.get("downloads")["queue"]
                if all(i["status"] in ("saved", "failed") for i in queue):
                    break
                time.sleep(.1)
        good, bad = queue
        self.assertEqual((good["status"], good["file"], good["title"]), ("saved", "Söng.m4a", "Söng"))
        self.assertIn("Creative Commons", good["license"])
        self.assertEqual((bad["status"], bad["message"]), ("failed", "Video unavailable"))
        self.assertEqual(self.get("state")["tracks"][0]["file"], "Söng.m4a")
        self.assertEqual(self.post("downloads", {"action": "clear"})["queue"], [])


@unittest.skipIf(os.name == "nt", "uses a Unix socket")
class Discord(ServerTest):
    def test_presence(self):
        frames, folder = [], tempfile.mkdtemp(dir="/tmp")   # socket paths must be short
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(folder + "/discord-ipc-0")
        listener.listen()
        self.addCleanup(listener.close)

        def discord():
            connection, _ = listener.accept()
            with connection:
                while header := connection.recv(8):
                    opcode, length = struct.unpack("<II", header)
                    frames.append((opcode, json.loads(connection.recv(length))))
                    connection.sendall(struct.pack("<II", 1, 2) + b"{}")
        threading.Thread(target=discord, daemon=True).start()

        def wait(condition):
            for _ in range(60):
                if condition():
                    return
                time.sleep(.1)
            self.fail(f"Timed out: {frames}")

        self.upload("a.mp3")
        self.post("reload")
        with mock.patch("sonar86lite_app.discord_presence.DiscordIPC._paths", return_value=[folder + "/discord-ipc-0"]):
            self.post("discord", {"enabled": True, "applicationID": ""})
            wait(lambda: self.get("discord")["status"] == "connected")
            self.assertEqual(frames[0], (0, {"v": 1, "client_id": "1584832057685577851"}))
            self.post("now-playing", {"file": "a.mp3", "duration": 100, "position": 10})
            wait(lambda: "activity" in frames[-1][1].get("args", {}))
            shown = frames[-1][1]["args"]["activity"]
            self.assertEqual((shown["type"], shown["details"]), (2, "a "))
            self.assertEqual(shown["timestamps"]["end"] - shown["timestamps"]["start"], 100_000)
            self.post("now-playing", {})
            wait(lambda: "activity" not in frames[-1][1]["args"])
            self.assertEqual(self.post("discord", {"enabled": False, "applicationID": "x"})["status"], "off")
        self.assertEqual(self.post("discord", {"enabled": True, "applicationID": "x"})["status"], "failed")


if __name__ == "__main__":
    unittest.main()
