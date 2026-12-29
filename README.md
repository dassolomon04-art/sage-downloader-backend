# Sage Downloader Backend (free, Render)

Free backend for the Sage AI Studio Video Downloader. yt-dlp + ffmpeg in Docker.
Public links only — **no login, no cookies, no card, no payment**.
Only download content you own or have permission to download.

## API
- `GET /` or `GET /health` → `{"ok": true, ...}`
- `POST /resolve` `{"url": "...", "format": "mp4"|"mp3", "quality": "best"|"1080"|"720"|"480"|"360"|"320"|"256"|"192"|"128"}`
  → `{"ok": true, "download_url": "/download/<token>", "filename": ..., "size": ...}`
- `GET /download/<token>` → file (link expires in 30 minutes)

MP4 prefers H.264+AAC (iPhone-friendly). MP3 quality is kbps (320 = highest).
One download at a time (Render free = 512 MB RAM); ~10 downloads/day is fine.
Free services sleep when idle — first request after a break can take 30–60s to wake.

## Deploy (GitHub → Render free, no card)
1. Create a GitHub repo (business account) e.g. `sage-downloader-backend`, push this folder:
   ```sh
   cd sage-downloader-backend
   git init && git add . && git commit -m "Sage downloader backend"
   git branch -M main
   git remote add origin https://github.com/<business-username>/sage-downloader-backend.git
   git push -u origin main
   ```
2. Render dashboard (dassolomon04@gmail.com) → **New + → Web Service** → connect the GitHub repo.
3. Runtime **Docker**, plan **Free**. `render.yaml` in this repo pre-fills name/plan/health check
   (or use **New + → Blueprint** and pick the repo).
4. Deploy. No card/payment step — if Render asks for one, stop; free plan does not need it.
5. Test: open `https://<service>.onrender.com/health`, then POST `/resolve` with a public reel.
6. Point Sage AI Studio's downloader at `https://<service>.onrender.com/resolve`
   (prepend the service origin to the returned `download_url`).

## Safety / India note
Render is a normal public cloud host; signing in with Google only shares your
name/email/profile with Render — no personal documents, no card. The backend
stores nothing permanently: files live in temp storage and expire in 30 minutes.
Some public posts are still login-walled by the platform for logged-out
extraction; those return an honest error instead of a fake success.
