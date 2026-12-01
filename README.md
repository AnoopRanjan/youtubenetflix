# CinePulse Bollywood — Pure Python Flask Streaming Platform (> 1,100 Full Movies)

A lightweight **Pure Python (Flask 3.1 + Jinja2)** movie streaming web application featuring **1,101 unique, verified free, full-length (> 1 hour, 62m–232m) Bollywood movies** across **8 non-overlapping sections**—engineered for reliable **in-app playback on Vercel & local deployment**.

## Why Videos Play Reliably Inside the App on Deployment
1. **Dynamic Deployment Origin Resolution (`ProxyFix` + `get_embed_origin()`)**: Resolves exact `https://<your-vercel-domain>` (no trailing slash) from `X-Forwarded-Proto` & `X-Forwarded-Host` and injects matching `origin=` into every YouTube embed frame.
2. **Referrer & Cross-Origin Headers**: Sends `Referrer-Policy: no-referrer-when-downgrade` and `Cross-Origin-Opener-Policy: same-origin-allow-popups` in both Flask (`@app.after_request`) and `vercel.json`.
3. **3-Server In-App Fallback & Python Mirror Resolver**:
   - **Server 1**: Official YouTube IFrame (`youtube.com/embed/...`)
   - **Server 2**: Privacy-enhanced `youtube-nocookie.com/embed/...`
   - **Server 3**: Python Mirror Resolver (`GET /api/find-mirror/<movie_id>`) automatically finds an alternate embeddable >1h upload on the fly if a publisher disables embedding.

## Local Execution
```bash
pip install -r requirements.txt
python app.py
```
Then open `http://127.0.0.1:8050/`.

## Vercel Deployment Configuration
- **Entrypoint**: `api/index.py` (exports Flask WSGI `app`)
- **Rewrites (`vercel.json`)**: `/static/(.*)` -> `/static/$1`, `/(.*)` -> `/api/index.py`
- **Framework Preset**: `Other` (no Build Command or frontend bundler needed)
- **Optional Env Vars**: `SECRET_KEY`, `YOUTUBE_API_KEY`
