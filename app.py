#!/usr/bin/env python3
"""Sage AI Studio free downloader backend (Render free tier).

POST /resolve {"url": "...", "format": "mp4"|"mp3", "quality": "best"|"1080"|"720"|"480"|"360"|"320"|"256"|"192"|"128"}
  -> {"ok": true, "download_url": "/download/<token>", "filename": ..., "size": ...}
GET  /download/<token>  -> file stream (attachment)
GET  /  and  /health    -> {"ok": true, ...}

Public links only. No login, no cookies, no credentials are used or accepted.
Only download content you own or have permission to download.
"""
import json, os, re, secrets, shutil, subprocess, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

PORT = int(os.environ.get("PORT", "10000"))
WORKDIR = tempfile.mkdtemp(prefix="sage-dl-")
FILES = {}            # token -> (path, filename, expiry)
LOCK = threading.Lock()
SEMAPHORE = threading.Semaphore(1)   # Render free = 512MB RAM: one download at a time
TTL = 30 * 60
ALLOWED_HOSTS = (
    "instagram.com", "youtube.com", "youtu.be", "facebook.com", "fb.watch",
    "tiktok.com", "x.com", "twitter.com", "vimeo.com", "dailymotion.com",
)
MP4_QUALITIES = {"best", "1080", "720", "480", "360"}
MP3_QUALITIES = {"320", "256", "192", "128"}


def cleanup():
    now = time.time()
    with LOCK:
        for tok, (path, _name, exp) in list(FILES.items()):
            if exp < now:
                FILES.pop(tok, None)
                try: os.remove(path)
                except OSError: pass


def valid_url(url):
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    host = p.hostname.lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def run_download(url, fmt, quality):
    """Run yt-dlp (no cookies/login). Returns (path, filename). Raises RuntimeError."""
    job = tempfile.mkdtemp(dir=WORKDIR)
    out = os.path.join(job, "%(title).80s.%(ext)s")
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--restrict-filenames",
           "--max-filesize", "100M", "--socket-timeout", "30",
           "--retries", "2", "-o", out]
    if fmt == "mp3":
        # Download audio (or best) then convert with ffmpeg directly:
        # yt-dlp postprocessing ffprobe probe fails on some hosts.
        cmd += ["-f", "bestaudio[ext=m4a]/bestaudio/best"]
    else:
        # Prefer H.264 (avc1) + AAC so iPhones play it; fall back to any best.
        if quality in MP4_QUALITIES and quality != "best":
            sel = (f"bestvideo[height<={quality}][vcodec^=avc1]+bestaudio[ext=m4a]/"
                   f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
                   f"best[height<={quality}]/best")
        else:
            sel = ("bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
                   "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best")
        cmd += ["-f", sel, "--merge-output-format", "mp4"]
    cmd.append(url)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        shutil.rmtree(job, ignore_errors=True)
        raise RuntimeError("Download timed out. Try again or a lower quality.")
    files = [os.path.join(job, f) for f in os.listdir(job)
             if not f.endswith((".part", ".ytdl"))]
    if proc.returncode != 0 or not files:
        shutil.rmtree(job, ignore_errors=True)
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[-1][:300] if err else "unknown error"
        # Friendly, honest errors; never suggest login/cookies.
        if re.search(r"401|403|login|private|sign in|empty media|cookies", detail, re.I):
            raise RuntimeError("This public link could not be fetched without a login "
                               "(platform blocked it). Check the link is public and try again.")
        raise RuntimeError(f"Could not download this link. {detail}")
    path = max(files, key=os.path.getsize)
    if fmt == "mp4":
        # iPhones cannot play VP9-in-MP4 (audio only, no picture).
        # Instagram often serves VP9, so transcode anything that is not
        # H.264/HEVC to H.264 + AAC, which iPhone Safari/Photos play.
        codec = ""
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name", "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=30)
            codec = (probe.stdout or "").strip().splitlines()[0].strip().lower() if probe.stdout.strip() else ""
        except Exception:
            codec = ""
        if codec not in ("h264", "hevc"):
            fixed = os.path.splitext(path)[0] + "_iphone.mp4"
            conv = subprocess.run(
                ["ffmpeg", "-y", "-i", path, "-c:v", "libx264",
                 "-preset", "superfast", "-crf", "21", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", fixed],
                capture_output=True, text=True, timeout=600)
            if conv.returncode != 0 or not os.path.exists(fixed):
                shutil.rmtree(job, ignore_errors=True)
                raise RuntimeError("Video conversion failed. Try again.")
            os.remove(path)
            path = fixed
    if fmt == "mp3":
        q = quality if quality in MP3_QUALITIES else "320"
        mp3 = os.path.splitext(path)[0] + "_audio.mp3"
        conv = None
        for codec in ("libmp3lame", "mp3"):
            conv = subprocess.run(["ffmpeg", "-y", "-i", path, "-vn",
                                   "-codec:a", codec, "-b:a", q + "k", mp3],
                                  capture_output=True, text=True, timeout=180)
            if conv.returncode == 0 and os.path.exists(mp3):
                break
        if conv.returncode != 0 or not os.path.exists(mp3):
            shutil.rmtree(job, ignore_errors=True)
            raise RuntimeError("Audio conversion failed. Try again.")
        os.remove(path)
        path = mp3
    return path, os.path.basename(path)


class Handler(BaseHTTPRequestHandler):
    server_version = "SageDownloader/1.0"

    def log_message(self, fmt, *args):  # keep logs small, no URLs with tokens
        print("%s %s" % (self.command, self.path.split("?")[0]))

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()

    def do_GET(self):
        cleanup()
        if self.path in ("/", "/health"):
            return self._json(200, {"ok": True, "service": "sage-downloader",
                                    "formats": ["mp4", "mp3"],
                                    "note": "POST /resolve {url, format, quality}. Public links only."})
        m = re.fullmatch(r"/download/([A-Za-z0-9_-]+)", self.path)
        if m:
            with LOCK:
                entry = FILES.get(m.group(1))
            if not entry or not os.path.exists(entry[0]):
                return self._json(404, {"ok": False, "error": "Link expired. Resolve again."})
            path, name, _exp = entry
            size = os.path.getsize(path)
            self.send_response(200); self._cors()
            self.send_header("Content-Type", "audio/mpeg" if name.endswith(".mp3") else "video/mp4")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(path, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 256 * 1024)
            return
        return self._json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        cleanup()
        if self.path != "/resolve":
            return self._json(404, {"ok": False, "error": "Not found"})
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 8192)
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._json(400, {"ok": False, "error": "Invalid JSON"})
        url = str(data.get("url", "")).strip()
        fmt = str(data.get("format", "mp4")).lower()
        quality = str(data.get("quality", "best")).lower().replace("p", "").replace("kbps", "").strip()
        if fmt not in ("mp4", "mp3"):
            return self._json(400, {"ok": False, "error": "format must be mp4 or mp3"})
        if not valid_url(url):
            return self._json(400, {"ok": False,
                                    "error": "Paste a public Instagram/YouTube (or supported) link."})
        if not SEMAPHORE.acquire(timeout=5):
            return self._json(429, {"ok": False, "error": "Server busy, try again in a minute."})
        try:
            path, name = run_download(url, fmt, quality)
        except RuntimeError as e:
            return self._json(502, {"ok": False, "error": str(e)})
        finally:
            SEMAPHORE.release()
        token = secrets.token_urlsafe(24)
        with LOCK:
            FILES[token] = (path, name, time.time() + TTL)
        return self._json(200, {"ok": True, "download_url": f"/download/{token}",
                                "filename": name, "size": os.path.getsize(path),
                                "format": fmt, "quality": quality})


if __name__ == "__main__":
    print(f"sage-downloader listening on :{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
