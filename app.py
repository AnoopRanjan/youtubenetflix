"""Pure Python Flask 3.1 Web Application for CinePulse Bollywood (>1 Hour Free Cinema).

Engineered for reliable in-app YouTube playback on Vercel Serverless and local WSGI:
- ProxyFix + dynamic deployment origin matching (no trailing slash)
- Referrer-Policy: no-referrer-when-downgrade on all responses
- Server-side multi-engine YouTube embed + automatic mirror resolver (/api/find-mirror/<id>)
- 1,101 unique verified >1 hour Bollywood movies across 8 non-overlapping sections
"""

import json
import os
import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote_plus, urlencode

from flask import Flask, jsonify, render_template, request, abort
import httpx
from werkzeug.middleware.proxy_fix import ProxyFix

ROOT_DIR = Path(__file__).resolve().parent
DATA_FILE = ROOT_DIR / "data" / "bollywood_movies.json"

SECTIONS = [
    {"id": "must_watch", "name": "Must Watch Bollywood Blockbusters"},
    {"id": "comedy_family", "name": "Comedy & Family Entertainers"},
    {"id": "action_crime", "name": "Action, Crime & Underworld Hits"},
    {"id": "thriller_horror", "name": "Thriller, Suspense & Horror"},
    {"id": "romance_musical", "name": "Romantic & Musical Hits"},
    {"id": "drama_social", "name": "Intense Drama & Social Cinema"},
    {"id": "retro_classics", "name": "Golden & Retro Classics (1950s\u20131980s)"},
    {"id": "hindi_dubbed", "name": "Pan-India & Hindi-Dubbed Hits"},
]
SECTION_MAP = {s["id"]: s["name"] for s in SECTIONS}

OFFICIAL_BOLLYWOOD_CHANNELS = {
    "goldmines", "goldmines bollywood", "rajshri", "shemaroo", "shemaroo movies",
    "shemaroo comedy", "venus", "venus movies", "venus bollywood films",
    "nh studioz", "nh comedy duniya", "ultra movie parlour", "ultra 4k movies",
    "eros universe", "eros universe bioscope", "eros universe big picture",
    "t-series", "zee music company", "soham rockstar entertainment",
    "b4u kadak", "b4u plus", "yash raj films", "red chillies entertainment", "pen movies",
}


def load_catalog() -> list[dict]:
    """Load and deduplicate verified >1 hour Bollywood movies."""
    if not DATA_FILE.exists():
        return []
    raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    seen_yt = set()
    clean = []
    for m in raw:
        vid = m.get("youtube_id", "")
        if int(m.get("duration_minutes", 0)) <= 60 or not vid or vid in seen_yt:
            continue
        seen_yt.add(vid)
        clean.append(m)
    return clean


MOVIES = load_catalog()
MOVIES_BY_ID = {m["id"]: m for m in MOVIES}
SECTION_COUNTS = {s["id"]: sum(1 for m in MOVIES if m.get("section_id") == s["id"]) for s in SECTIONS}
ALL_GENRES = sorted({g for m in MOVIES for g in m.get("genres", [])})
ALL_ERAS = ["2020s", "2010s", "2000s", "1990s", "1970s-80s", "1950s-60s"]
STUDIO_FILTERS = ["Shemaroo", "Goldmines", "Rajshri", "Venus", "NH ", "Ultra", "Eros", "T-Series", "Zee", "B4U", "Pen", "Tips", "Eagle"]


def classify_channel(channel_name: str) -> str:
    lowered = (channel_name or "").strip().lower()
    for official in OFFICIAL_BOLLYWOOD_CHANNELS:
        if official in lowered:
            return "official"
    return "archival"


def parse_iso8601_duration(duration_str: str) -> tuple[str, int]:
    if not duration_str:
        return ("N/A", 0)
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", duration_str)
    if not m:
        return (duration_str, 0)
    h, mins, secs = int(m.group(1) or 0), int(m.group(2) or 0), int(m.group(3) or 0)
    total_sec = h * 3600 + mins * 60 + secs
    label = f"{h}:{mins:02d}:{secs:02d}" if h > 0 else f"{mins}:{secs:02d}"
    return (label, total_sec)


def get_embed_origin() -> str:
    """Compute exact scheme://host (no trailing slash) for Vercel & local deployment."""
    proto = request.headers.get("X-Forwarded-Proto", request.scheme or "http").split(",")[0].strip()
    host = request.headers.get("X-Forwarded-Host", request.host or "127.0.0.1:8050").split(",")[0].strip()
    return f"{proto}://{host}".rstrip("/")


def build_embed_url(video_id: str, origin: str, nocookie: bool = False, autoplay: int = 0) -> str:
    domain = "https://www.youtube-nocookie.com" if nocookie else "https://www.youtube.com"
    params = urlencode({
        "rel": "0",
        "modestbranding": "1",
        "playsinline": "1",
        "enablejsapi": "1",
        "autoplay": str(autoplay),
        "origin": origin,
    })
    return f"{domain}/embed/{video_id}?{params}"


def _parse_dur_text(txt: str) -> int:
    if not txt:
        return 0
    parts = [int(p) for p in txt.strip().split(":") if p.isdigit()]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0


def _walk_yt_videos(obj, out: list[dict]):
    if isinstance(obj, dict):
        if "videoRenderer" in obj:
            vr = obj["videoRenderer"]
            vid = vr.get("videoId")
            if vid and len(vid) == 11:
                title_runs = vr.get("title", {}).get("runs") or []
                title = "".join(r.get("text", "") for r in title_runs) or vr.get("title", {}).get("simpleText", "")
                dur_txt = vr.get("lengthText", {}).get("simpleText") or ""
                dur_sec = _parse_dur_text(dur_txt)
                ch_runs = vr.get("ownerText", {}).get("runs") or vr.get("longBylineText", {}).get("runs") or []
                ch = ch_runs[0].get("text", "Official Channel") if ch_runs else "Official Channel"
                if dur_sec > 3600 and title:
                    out.append({"video_id": vid, "title": title, "channel": ch, "duration_sec": dur_sec})
        for v in obj.values():
            _walk_yt_videos(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_yt_videos(item, out)


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SECRET_KEY", "cinepulse-bollywood-vercel-secret-2026")


@app.after_request
def inject_embed_security_headers(response):
    """Guarantee YouTube receives a valid referrer & permissions on Vercel & localhost."""
    response.headers["Referrer-Policy"] = "no-referrer-when-downgrade"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    return response


@app.context_processor
def inject_globals():
    theme = request.cookies.get("cinepulse_theme", "white")
    if theme not in ("white", "netflix"):
        theme = "white"
    return {
        "sections": SECTIONS,
        "section_counts": SECTION_COUNTS,
        "total_movies": len(MOVIES),
        "initial_theme": theme,
        "embed_origin": get_embed_origin(),
    }


def _filter_movies(
    section: str = "All",
    genre: str = "All",
    era: str = "All",
    channel: str = "All",
    min_minutes: int = 61,
    q: str = "",
    sort: str = "default",
) -> list[dict]:
    items = [m for m in MOVIES if int(m.get("duration_minutes", 0)) >= max(61, min_minutes)]
    if section and section != "All":
        items = [m for m in items if m.get("section_id") == section]
    if genre and genre != "All":
        items = [m for m in items if genre in m.get("genres", [])]
    if era and era != "All":
        items = [m for m in items if m.get("era") == era]
    if channel and channel != "All":
        cl = channel.lower()
        items = [m for m in items if cl in m.get("channel_name", "").lower()]
    if q and q.strip():
        ql = q.strip().lower()
        items = [
            m for m in items
            if ql in m.get("title", "").lower()
            or ql in m.get("cast", "").lower()
            or ql in m.get("director", "").lower()
            or ql in m.get("channel_name", "").lower()
            or ql in m.get("section_name", "").lower()
            or any(ql in g.lower() for g in m.get("genres", []))
        ]

    if sort == "rating":
        items.sort(key=lambda m: -float(m.get("imdb_rating", 0)))
    elif sort == "longest":
        items.sort(key=lambda m: -int(m.get("duration_minutes", 0)))
    elif sort == "newest":
        items.sort(key=lambda m: -int(m.get("year", 0)))
    elif sort == "oldest":
        items.sort(key=lambda m: int(m.get("year", 0)))
    elif sort == "title":
        items.sort(key=lambda m: m.get("title", "").lower())
    return items


# ==========================================
# Pure Python HTML Routes (Jinja2)
# ==========================================
@app.route("/")
def index():
    hero = MOVIES[0] if MOVIES else None
    seen_on_home = {hero["id"]} if hero else set()

    section_rails = []
    for sec in SECTIONS:
        full_sec = [m for m in MOVIES if m.get("section_id") == sec["id"]]
        rail_items = [m for m in full_sec if m["id"] not in seen_on_home][:20]
        for m in rail_items:
            seen_on_home.add(m["id"])
        section_rails.append({
            "id": sec["id"],
            "name": sec["name"],
            "total_count": len(full_sec),
            "movies": rail_items,
        })

    min_len = min((m["duration_minutes"] for m in MOVIES), default=61)
    max_len = max((m["duration_minutes"] for m in MOVIES), default=200)
    studio_count = len({m.get("channel_name", "") for m in MOVIES})

    return render_template(
        "index.html",
        active_nav="home",
        hero=hero,
        hero_embed_url=build_embed_url(hero["youtube_id"], get_embed_origin(), autoplay=0) if hero else "",
        section_rails=section_rails,
        min_len=min_len,
        max_len=max_len,
        studio_count=studio_count,
    )


@app.route("/must-watch")
def must_watch():
    return _render_catalog(forced_section="must_watch", active_nav="must-watch", heading="Must Watch Bollywood Blockbusters")


@app.route("/section/<section_id>")
def section_view(section_id: str):
    if section_id not in SECTION_MAP:
        abort(404)
    return _render_catalog(forced_section=section_id, active_nav="catalog", heading=SECTION_MAP[section_id])


@app.route("/movies")
def movies_catalog():
    return _render_catalog(forced_section=None, active_nav="catalog", heading="All Verified Free Bollywood Movies (> 1 Hour)")


def _render_catalog(forced_section: Optional[str], active_nav: str, heading: str):
    section = forced_section or request.args.get("section", "All")
    genre = request.args.get("genre", "All")
    era = request.args.get("era", "All")
    channel = request.args.get("channel", "All")
    min_minutes = request.args.get("min_minutes", default=61, type=int) or 61
    q = request.args.get("q", "")
    sort = request.args.get("sort", "default")
    page = max(1, request.args.get("page", default=1, type=int) or 1)
    per_page = 48

    filtered = _filter_movies(section, genre, era, channel, min_minutes, q, sort)
    total_filtered = len(filtered)
    total_pages = max(1, (total_filtered + per_page - 1) // per_page)
    if page > total_pages:
        page = 1
    start = (page - 1) * per_page
    page_items = filtered[start : start + per_page]

    return render_template(
        "catalog.html",
        active_nav=active_nav,
        heading=heading,
        forced_section=forced_section,
        selected_section=section,
        selected_genre=genre,
        selected_era=era,
        selected_channel=channel,
        min_minutes=min_minutes,
        search_query=q,
        sort=sort,
        page=page,
        total_pages=total_pages,
        total_filtered=total_filtered,
        start_idx=start + 1 if total_filtered else 0,
        end_idx=min(start + per_page, total_filtered),
        movies=page_items,
        all_genres=ALL_GENRES,
        all_eras=ALL_ERAS,
        studio_filters=STUDIO_FILTERS,
    )


@app.route("/watch/<int:movie_id>")
def watch(movie_id: int):
    movie = MOVIES_BY_ID.get(movie_id)
    if not movie:
        abort(404)

    origin = get_embed_origin()
    embed_primary = build_embed_url(movie["youtube_id"], origin, nocookie=False, autoplay=0)
    embed_nocookie = build_embed_url(movie["youtube_id"], origin, nocookie=True, autoplay=0)

    # Related movies strictly from the same exclusive section (never repeating current movie)
    same_section = [m for m in MOVIES if m["section_id"] == movie["section_id"] and m["id"] != movie["id"]][:12]
    next_id = same_section[0]["id"] if same_section else ((movie["id"] % len(MOVIES)) + 1)

    return render_template(
        "watch.html",
        active_nav="catalog",
        movie=movie,
        embed_primary=embed_primary,
        embed_nocookie=embed_nocookie,
        same_section_movies=same_section,
        next_movie_id=next_id,
    )


@app.route("/watchlist")
def watchlist():
    return render_template("watchlist.html", active_nav="watchlist")


@app.route("/verify")
def verify_console():
    return render_template("verify.html", active_nav="verify")


# ==========================================
# JSON APIs (Playback Verification, Auto-Mirror, Filters)
# ==========================================
@app.route("/api/health")
def api_health():
    return jsonify({
        "status": "ok",
        "mode": "pure-python-flask-jinja2",
        "total_movies": len(MOVIES),
        "unique_youtube_ids": len({m["youtube_id"] for m in MOVIES}),
        "minimum_duration_minutes": min((m["duration_minutes"] for m in MOVIES), default=0),
        "sections": SECTION_COUNTS,
        "embed_origin": get_embed_origin(),
        "youtube_api_configured": bool(os.getenv("YOUTUBE_API_KEY", "").strip()),
    })


@app.route("/api/movies")
def api_movies():
    section = request.args.get("section", "All")
    genre = request.args.get("genre", "All")
    era = request.args.get("era", "All")
    channel = request.args.get("channel", "All")
    min_minutes = max(61, request.args.get("min_minutes", default=61, type=int) or 61)
    q = request.args.get("q", "")
    sort = request.args.get("sort", "default")
    offset = max(0, request.args.get("offset", default=0, type=int) or 0)
    limit = min(1500, max(1, request.args.get("limit", default=100, type=int) or 100))

    items = _filter_movies(section, genre, era, channel, min_minutes, q, sort)
    return jsonify({
        "count": len(items),
        "offset": offset,
        "limit": limit,
        "min_minutes_enforced": min_minutes,
        "items": items[offset : offset + limit],
    })


@app.route("/api/movies/by-ids", methods=["POST"])
def api_movies_by_ids():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") or []
    result = []
    for raw_id in ids[:100]:
        try:
            m = MOVIES_BY_ID.get(int(raw_id))
            if m:
                result.append(m)
        except (TypeError, ValueError):
            continue
    return jsonify({"items": result})


@app.route("/api/verify-video", methods=["POST"])
def api_verify_video():
    data = request.get_json(silent=True) or {}
    vid = str(data.get("video_id", "")).strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
        return jsonify({"error": "Valid 11-character YouTube video ID required"}), 400

    oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json"
    embed_url = f"https://www.youtube.com/embed/{vid}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    try:
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
            oe_resp = client.get(oembed_url)
            if oe_resp.status_code != 200:
                return jsonify({
                    "video_id": vid,
                    "playable": False,
                    "oembed_status": oe_resp.status_code,
                    "message": "Video unavailable or embedding restricted by studio.",
                })
            oe_data = oe_resp.json()
            emb_resp = client.get(embed_url)
            return jsonify({
                "video_id": vid,
                "playable": emb_resp.status_code == 200,
                "oembed_status": oe_resp.status_code,
                "embed_status": emb_resp.status_code,
                "title": oe_data.get("title", ""),
                "channel_name": oe_data.get("author_name", ""),
                "channel_classification": classify_channel(oe_data.get("author_name", "")),
                "message": "Verified embeddable stream." if emb_resp.status_code == 200 else "Embed blocked.",
            })
    except httpx.HTTPError as exc:
        return jsonify({"video_id": vid, "playable": False, "message": f"Network error: {exc.__class__.__name__}"})


@app.route("/api/find-mirror/<int:movie_id>")
def api_find_mirror(movie_id: int):
    """Find an alternate embeddable >1hr YouTube upload for the same movie in Python."""
    movie = MOVIES_BY_ID.get(movie_id)
    if not movie:
        return jsonify({"found": False, "message": "Movie not found"}), 404

    query = f"{movie['title']} full hindi movie"
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp=EgIYAg%253D%253D"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    origin = get_embed_origin()

    try:
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
            resp = client.get(search_url)
            m = re.search(r'var ytInitialData = (\{.*?\});</script>', resp.text)
            candidates = []
            if m:
                _walk_yt_videos(json.loads(m.group(1)), candidates)

            for cand in candidates:
                alt_vid = cand["video_id"]
                if alt_vid == movie["youtube_id"]:
                    continue
                oe = client.get(f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={alt_vid}&format=json")
                if oe.status_code == 200:
                    return jsonify({
                        "found": True,
                        "video_id": alt_vid,
                        "channel_name": cand["channel"],
                        "duration_minutes": round(cand["duration_sec"] / 60),
                        "embed_url": build_embed_url(alt_vid, origin, nocookie=False, autoplay=1),
                        "youtube_url": f"https://www.youtube.com/watch?v={alt_vid}",
                    })
    except Exception as exc:
        return jsonify({"found": False, "message": f"Mirror lookup skipped: {exc.__class__.__name__}"})

    return jsonify({"found": False, "message": "No alternate upload returned right now."})


@app.route("/api/youtube/search")
def api_youtube_search():
    q = request.args.get("q", "Bollywood full hindi movie")
    max_results = min(20, max(1, request.args.get("max_results", default=8, type=int) or 8))
    api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
    links = [
        {
            "label": f"YouTube >20m Search: {q}",
            "url": f"https://www.youtube.com/results?search_query={quote_plus(q + ' full hindi movie')}&sp=EgIYAg%253D%253D",
        },
        {
            "label": "Official Channels Search",
            "url": f"https://www.youtube.com/results?search_query={quote_plus(q + ' Shemaroo OR Goldmines OR Rajshri full movie')}&sp=EgIYAg%253D%253D",
        },
    ]
    if not api_key:
        return jsonify({
            "mode": "fallback_links",
            "message": "Set YOUTUBE_API_KEY in Vercel environment variables for live YouTube Data API v3 >1hr discovery.",
            "items": [],
            "search_links": links,
        })

    origin = get_embed_origin()
    with httpx.Client(timeout=10.0) as client:
        r = client.get(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet", "q": f"{q.strip()} full hindi movie",
                "type": "video", "videoDuration": "long", "videoEmbeddable": "true",
                "maxResults": max_results, "key": api_key,
            },
        )
        if r.status_code != 200:
            return jsonify({"error": "YouTube Data API request failed"}), r.status_code
        raw_items = r.json().get("items", [])
        vids = [it["id"]["videoId"] for it in raw_items if it.get("id", {}).get("videoId")]
        details = {}
        if vids:
            dr = client.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails,status", "id": ",".join(vids), "key": api_key},
            )
            if dr.status_code == 200:
                for v in dr.json().get("items", []):
                    details[v["id"]] = v
        out = []
        for it in raw_items:
            sn = it.get("snippet", {})
            vid = it.get("id", {}).get("videoId")
            if not vid:
                continue
            d = details.get(vid, {})
            dur_label, total_sec = parse_iso8601_duration(d.get("contentDetails", {}).get("duration", ""))
            if total_sec <= 3600 or not d.get("status", {}).get("embeddable", True):
                continue
            ch = sn.get("channelTitle", "YouTube")
            out.append({
                "title": sn.get("title", "Untitled"),
                "channel_name": ch,
                "channel_classification": classify_channel(ch),
                "youtube_id": vid,
                "duration_minutes": round(total_sec / 60),
                "duration_label": dur_label,
                "embed_url": build_embed_url(vid, origin, autoplay=1),
                "youtube_url": f"https://www.youtube.com/watch?v={vid}",
            })
        return jsonify({"mode": "youtube_api_v3", "items": out, "search_links": links})


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8050"))
    print(f"CinePulse Bollywood Python App running at http://{host}:{port}")
    app.run(host=host, port=port, debug=False)
