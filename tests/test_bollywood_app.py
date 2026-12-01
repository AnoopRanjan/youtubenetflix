"""Automated tests for Pure Python Flask CinePulse Bollywood (>=1000 unique >1h movies)."""

import json
import re
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import app, classify_channel, parse_iso8601_duration  # noqa: E402


client = app.test_client()


def test_python_flask_structure_and_vercel_config():
    assert (ROOT_DIR / "app.py").exists()
    assert (ROOT_DIR / "api" / "index.py").exists()
    assert (ROOT_DIR / "templates" / "base.html").exists()
    assert (ROOT_DIR / "templates" / "watch.html").exists()
    assert (ROOT_DIR / "static" / "css" / "styles.css").exists()
    assert (ROOT_DIR / "static" / "js" / "player.js").exists()

    vercel_cfg = json.loads((ROOT_DIR / "vercel.json").read_text(encoding="utf-8"))
    assert any(r["destination"] == "/api/index.py" for r in vercel_cfg["rewrites"])
    headers = {h["key"]: h["value"] for h in vercel_cfg["headers"][0]["headers"]}
    assert headers["Referrer-Policy"] == "no-referrer-when-downgrade"


def test_at_least_1000_unique_movies_strictly_over_1_hour_no_repeats():
    movies = json.loads((ROOT_DIR / "data" / "bollywood_movies.json").read_text(encoding="utf-8"))
    assert len(movies) >= 1000

    seen_ids = set()
    seen_yt = set()
    seen_titles = set()
    section_ids = {}

    for m in movies:
        assert m["duration_minutes"] > 60
        assert m["duration_seconds"] > 3600
        assert len(m["youtube_id"]) == 11
        assert m["id"] not in seen_ids
        assert m["youtube_id"] not in seen_yt
        seen_ids.add(m["id"])
        seen_yt.add(m["youtube_id"])

        norm_t = re.sub(r"[^a-z0-9]", "", re.sub(r"\b(19[4-9]\d|20[0-2]\d)\b", "", m["title"].lower()))
        if len(norm_t) >= 3:
            assert norm_t not in seen_titles
            seen_titles.add(norm_t)

        section_ids.setdefault(m["section_id"], set()).add(m["youtube_id"])

    assert sum(len(v) for v in section_ids.values()) == len(movies)


def test_flask_pages_and_vercel_origin_resolution():
    for path in ("/", "/must-watch", "/movies", "/section/comedy_family", "/watch/1", "/watchlist", "/verify"):
        res = client.get(path)
        assert res.status_code == 200, f"Failed route {path}"
        assert res.headers.get("Referrer-Policy") == "no-referrer-when-downgrade"

    # Simulate Vercel reverse proxy headers on /watch/1
    vercel_watch = client.get(
        "/watch/1",
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "cinepulse-bollywood.vercel.app"},
    )
    assert vercel_watch.status_code == 200
    html = vercel_watch.get_data(as_text=True)
    assert "https%3A%2F%2Fcinepulse-bollywood.vercel.app" in html
    assert "no-referrer-when-downgrade" in html


def test_api_health_movies_and_helpers(monkeypatch):
    h = client.get("/api/health").get_json()
    assert h["status"] == "ok"
    assert h["mode"] == "pure-python-flask-jinja2"
    assert h["total_movies"] >= 1000
    assert h["minimum_duration_minutes"] > 60
    assert sum(h["sections"].values()) == h["total_movies"]

    m = client.get("/api/movies?section=action_crime&min_minutes=90&limit=10").get_json()
    assert m["count"] > 0
    assert all(it["section_id"] == "action_crime" and it["duration_minutes"] >= 90 for it in m["items"])

    by_ids = client.post("/api/movies/by-ids", json={"ids": [1, 2]}).get_json()
    assert len(by_ids["items"]) == 2

    bad = client.post("/api/verify-video", json={"video_id": "invalid"})
    assert bad.status_code == 400

    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    srch = client.get("/api/youtube/search?q=Hera+Pheri")
    assert srch.status_code == 200
    assert srch.get_json()["mode"] == "fallback_links"

    assert classify_channel("Goldmines Bollywood") == "official"
    assert parse_iso8601_duration("PT2H18M4S") == ("2:18:04", 8284)
