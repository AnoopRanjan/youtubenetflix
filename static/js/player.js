/* CinePulse Bollywood Python Web App — In-App Multi-Server YouTube Player & UI Controller */

window.CinePulseStore = (function () {
    const KEY_WATCHLIST = "cinepulse_bw_watchlist_v1";
    const KEY_PROGRESS = "cinepulse_bw_progress_v1";
    const KEY_THEME = "cinepulse_bw_theme_v1";

    function readJson(key, fallback) {
        try {
            const raw = localStorage.getItem(key);
            return raw ? JSON.parse(raw) : fallback;
        } catch (_) {
            return fallback;
        }
    }

    function writeJson(key, val) {
        try {
            localStorage.setItem(key, JSON.stringify(val));
        } catch (_) {}
    }

    return {
        getTheme() {
            const t = localStorage.getItem(KEY_THEME);
            return t === "netflix" || t === "white" ? t : null;
        },
        setTheme(theme) {
            try {
                localStorage.setItem(KEY_THEME, theme);
                document.cookie = `cinepulse_theme=${theme};path=/;max-age=31536000;SameSite=Lax`;
            } catch (_) {}
        },
        getWatchlist() {
            return readJson(KEY_WATCHLIST, []);
        },
        isInWatchlist(movieId) {
            return this.getWatchlist().includes(Number(movieId));
        },
        toggleWatchlist(movieId) {
            const id = Number(movieId);
            const list = this.getWatchlist();
            const idx = list.indexOf(id);
            let added = false;
            if (idx >= 0) list.splice(idx, 1);
            else {
                list.push(id);
                added = true;
            }
            writeJson(KEY_WATCHLIST, list);
            return added;
        },
        getProgress(movieId) {
            const map = readJson(KEY_PROGRESS, {});
            return map[String(movieId)] || { progress: 0, seconds: 0, completed: false };
        },
        setProgress(movieId, pct, seconds, completed = false) {
            const map = readJson(KEY_PROGRESS, {});
            const prev = map[String(movieId)] || { progress: 0, seconds: 0, completed: false };
            const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
            map[String(movieId)] = {
                progress: completed ? 100 : Math.max(prev.progress || 0, clamped),
                seconds: Number(seconds) || 0,
                completed: Boolean(completed || prev.completed || clamped >= 95),
                updatedAt: Date.now(),
            };
            writeJson(KEY_PROGRESS, map);
        },
    };
})();

(function () {
    let ytApiReady = false;
    const activePlayers = {};
    const pollTimers = {};

    window.onYouTubeIframeAPIReady = function () {
        ytApiReady = true;
        attachWatchPagePlayer();
        attachInlinePlayers();
    };

    function showToast(msg) {
        const root = document.getElementById("toastRoot");
        if (!root) return;
        const item = document.createElement("div");
        item.className = "toast-item";
        item.textContent = msg;
        root.appendChild(item);
        setTimeout(() => item.remove(), 3400);
    }
    window.showToast = showToast;

    function buildEmbedSrc(videoId, nocookie = false, autoplay = 1, startSec = 0) {
        const domain = nocookie ? "https://www.youtube-nocookie.com" : "https://www.youtube.com";
        const origin = encodeURIComponent(window.location.origin);
        const startPart = startSec > 10 ? `&start=${Math.floor(startSec)}` : "";
        return `${domain}/embed/${encodeURIComponent(videoId)}?rel=0&modestbranding=1&playsinline=1&enablejsapi=1&autoplay=${autoplay}&origin=${origin}${startPart}`;
    }

    function createIframeHtml(iframeId, src, title, movieId) {
        const safeTitle = String(title || "Official Movie").replace(/"/g, "&quot;");
        return `
            <iframe
                id="${iframeId}"
                class="yt-stream-frame inline-yt-iframe"
                data-movie-id="${movieId}"
                src="${src}"
                title="${safeTitle} - Full Movie Stream"
                referrerpolicy="no-referrer-when-downgrade"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                allowfullscreen
            ></iframe>`;
    }

    function attachTracker(iframeEl, onPlayerError) {
        if (!ytApiReady || typeof YT === "undefined" || !YT.Player || !iframeEl || !iframeEl.id) return;
        const movieId = iframeEl.dataset.movieId;
        if (activePlayers[iframeEl.id]) return;

        try {
            activePlayers[iframeEl.id] = new YT.Player(iframeEl.id, {
                events: {
                    onStateChange: (ev) => {
                        if (ev.data === YT.PlayerState.PLAYING) {
                            clearInterval(pollTimers[iframeEl.id]);
                            pollTimers[iframeEl.id] = setInterval(() => {
                                const p = activePlayers[iframeEl.id];
                                if (!p || typeof p.getDuration !== "function") return;
                                const dur = p.getDuration();
                                const cur = p.getCurrentTime();
                                if (dur > 0 && movieId) {
                                    const pct = Math.min(100, Math.round((cur / dur) * 100));
                                    window.CinePulseStore.setProgress(movieId, pct, cur, false);
                                    const bar = document.getElementById("watchProgressBar");
                                    const txt = document.getElementById("watchProgressPct");
                                    if (bar) bar.style.width = `${pct}%`;
                                    if (txt) txt.textContent = `${pct}%`;
                                }
                            }, 5000);
                        } else if (ev.data === YT.PlayerState.ENDED) {
                            clearInterval(pollTimers[iframeEl.id]);
                            if (movieId) window.CinePulseStore.setProgress(movieId, 100, 0, true);
                        } else if (ev.data === YT.PlayerState.PAUSED) {
                            clearInterval(pollTimers[iframeEl.id]);
                        }
                    },
                    onError: (ev) => {
                        if (typeof onPlayerError === "function") {
                            onPlayerError(ev?.data);
                        }
                    },
                },
            });
        } catch (_) {}
    }

    function attachInlinePlayers() {
        document.querySelectorAll(".inline-yt-iframe").forEach((iframeEl) => {
            if (iframeEl.id === "mainWatchIframe") return;
            attachTracker(iframeEl, async () => {
                const stage = iframeEl.closest(".video-stage-box");
                const movieId = iframeEl.dataset.movieId;
                if (!stage || !movieId) return;
                // Attempt Python mirror automatically inline
                try {
                    const r = await fetch(`/api/find-mirror/${movieId}`);
                    const data = await r.json();
                    if (data.found && data.video_id) {
                        const newSrc = buildEmbedSrc(data.video_id, false, 1, 0);
                        stage.innerHTML = createIframeHtml(`mirrorInline-${movieId}-${Date.now()}`, newSrc, "Bollywood Mirror", movieId);
                        showToast(`Switched inline stream to mirror (${data.channel_name}).`);
                        return;
                    }
                } catch (_) {}
                const ytUrl = stage.dataset.youtubeUrl || `https://www.youtube.com/watch?v=${stage.dataset.youtubeId}`;
                stage.innerHTML = `
                    <div class="embed-fallback-overlay">
                        <div class="fallback-card">
                            <p style="margin:0 0 0.65rem;font-size:0.84rem;">Embed blocked by studio. Watch on Watch Page or YouTube:</p>
                            <div class="fallback-actions">
                                <a href="/watch/${movieId}" class="btn-primary-red">Open Watch Page</a>
                                <a href="${ytUrl}" target="_blank" rel="noopener noreferrer" class="btn-secondary">YouTube &#8599;</a>
                            </div>
                        </div>
                    </div>`;
            });
        });
    }

    // Dedicated /watch/<id> multi-server controller
    function attachWatchPagePlayer() {
        const frame = document.getElementById("mainWatchIframe");
        if (!frame) return;
        const movieId = frame.dataset.movieId;
        const statusEl = document.getElementById("watchSourceStatus");
        const fallbackOverlay = document.getElementById("watchFallbackOverlay");
        let triedNocookie = false;
        let triedMirror = false;

        attachTracker(frame, async (errCode) => {
            if (!triedNocookie) {
                triedNocookie = true;
                window.switchWatchServer("nocookie");
                showToast(`Embed code ${errCode || "150"}: auto-switching to Server 2 (Nocookie)...`);
                return;
            }
            if (!triedMirror) {
                triedMirror = true;
                await window.loadPythonMirror(movieId);
                return;
            }
            if (fallbackOverlay) fallbackOverlay.hidden = false;
            if (statusEl) statusEl.textContent = "Embed restricted by publisher. Open official link or retry mirror.";
        });
    }

    window.switchWatchServer = function (mode) {
        const frame = document.getElementById("mainWatchIframe");
        const overlay = document.getElementById("watchFallbackOverlay");
        const statusEl = document.getElementById("watchSourceStatus");
        if (!frame) return;

        if (overlay) overlay.hidden = true;
        const vid = frame.dataset.youtubeId;
        const movieId = frame.dataset.movieId;
        const prog = window.CinePulseStore.getProgress(movieId);

        document.querySelectorAll(".server-btn").forEach((b) => {
            b.classList.toggle("active", b.dataset.server === mode);
        });

        const useNocookie = mode === "nocookie";
        const newSrc = buildEmbedSrc(vid, useNocookie, 1, prog.completed ? 0 : prog.seconds);
        delete activePlayers[frame.id];
        frame.src = newSrc;

        if (statusEl) {
            statusEl.textContent = useNocookie
                ? "Streaming via Server 2 (Privacy-Enhanced YouTube Nocookie Player)."
                : "Streaming via Server 1 (Official Studio YouTube Player).";
        }
        setTimeout(attachWatchPagePlayer, 300);
    };

    window.loadPythonMirror = async function (movieId) {
        const frame = document.getElementById("mainWatchIframe");
        const overlay = document.getElementById("watchFallbackOverlay");
        const statusEl = document.getElementById("watchSourceStatus");
        if (!frame) return;

        document.querySelectorAll(".server-btn").forEach((b) => {
            b.classList.toggle("active", b.dataset.server === "mirror");
        });
        if (statusEl) statusEl.textContent = "Searching Python server for verified >1hr embeddable mirror...";

        try {
            const resp = await fetch(`/api/find-mirror/${movieId}`);
            const data = await resp.json();
            if (data.found && data.video_id) {
                if (overlay) overlay.hidden = true;
                delete activePlayers[frame.id];
                frame.src = buildEmbedSrc(data.video_id, false, 1, 0);
                if (statusEl) {
                    statusEl.textContent = `Switched to verified Python mirror on ${data.channel_name} (${data.duration_minutes}m).`;
                }
                showToast(`Mirror loaded from ${data.channel_name}!`);
                setTimeout(attachWatchPagePlayer, 300);
                return true;
            }
        } catch (_) {}

        if (overlay) overlay.hidden = false;
        if (statusEl) statusEl.textContent = "No alternate embed mirror returned; watch directly on YouTube.";
        return false;
    };

    function applyTheme(theme) {
        const resolved = theme === "netflix" ? "netflix" : "white";
        document.body.dataset.theme = resolved;
        window.CinePulseStore.setTheme(resolved);
        const icon = document.getElementById("themeToggleIcon");
        const label = document.getElementById("themeToggleLabel");
        if (resolved === "netflix") {
            if (icon) icon.textContent = "\u2600\uFE0F";
            if (label) label.textContent = "White Background";
        } else {
            if (icon) icon.textContent = "\uD83C\uDF19";
            if (label) label.textContent = "Netflix Theme";
        }
    }

    function syncWatchlistUi() {
        const ids = window.CinePulseStore.getWatchlist();
        const cntEl = document.getElementById("watchlistCount");
        if (cntEl) cntEl.textContent = String(ids.length);

        document.querySelectorAll(".toggle-watch-btn[data-movie-id]").forEach((btn) => {
            const saved = ids.includes(Number(btn.dataset.movieId));
            btn.classList.toggle("saved", saved);
            btn.innerHTML = saved ? "&#9733;" : "&#9734;";
        });

        document.querySelectorAll(".card-progress-fill[data-movie-id]").forEach((bar) => {
            const prog = window.CinePulseStore.getProgress(bar.dataset.movieId);
            if (prog.progress > 0) {
                bar.style.width = `${prog.progress}%`;
                bar.parentElement.hidden = false;
            }
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        const savedTheme = window.CinePulseStore.getTheme() || document.body.dataset.theme || "white";
        applyTheme(savedTheme);
        syncWatchlistUi();

        document.getElementById("themeToggleBtn")?.addEventListener("click", () => {
            const next = document.body.dataset.theme === "netflix" ? "white" : "netflix";
            applyTheme(next);
            showToast(next === "netflix" ? "Switched to Netflix Dark Theme" : "Switched to White Background");
        });

        // Horizontal scroll arrows
        document.querySelectorAll(".row-scroll-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                const track = document.getElementById(btn.dataset.target);
                if (!track) return;
                track.scrollBy({ left: Number(btn.dataset.dir || "1") * 680, behavior: "smooth" });
            });
        });

        // Play inline on card thumbnail click
        document.querySelectorAll(".netflix-play-overlay").forEach((overlay) => {
            overlay.addEventListener("click", () => {
                const stage = overlay.closest(".video-stage-box");
                if (!stage) return;
                const movieId = stage.dataset.movieId;
                const ytId = stage.dataset.youtubeId;
                const title = stage.dataset.title;
                const prog = window.CinePulseStore.getProgress(movieId);
                const src = buildEmbedSrc(ytId, false, 1, prog.completed ? 0 : prog.seconds);
                const iframeId = `inlineFrame-${movieId}-${Date.now()}`;
                stage.innerHTML = createIframeHtml(iframeId, src, title, movieId);
                attachInlinePlayers();
            });
        });

        // Watchlist buttons
        document.querySelectorAll(".toggle-watch-btn[data-movie-id]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const added = window.CinePulseStore.toggleWatchlist(btn.dataset.movieId);
                syncWatchlistUi();
                showToast(added ? "Added to Watchlist." : "Removed from Watchlist.");
            });
        });

        // Watch page Theatre & Fullscreen toggles
        document.getElementById("watchTheatreBtn")?.addEventListener("click", () => {
            document.getElementById("watchLayout")?.classList.toggle("theatre-expanded");
        });

        document.getElementById("watchFullscreenBtn")?.addEventListener("click", () => {
            const stage = document.getElementById("watchStageWrap");
            if (!stage) return;
            if (!document.fullscreenElement) stage.requestFullscreen?.();
            else document.exitFullscreen?.();
        });

        document.getElementById("watchMarkDoneBtn")?.addEventListener("click", () => {
            const frame = document.getElementById("mainWatchIframe");
            if (!frame) return;
            window.CinePulseStore.setProgress(frame.dataset.movieId, 100, 0, true);
            const bar = document.getElementById("watchProgressBar");
            const txt = document.getElementById("watchProgressPct");
            if (bar) bar.style.width = "100%";
            if (txt) txt.textContent = "100%";
            showToast("Marked movie as watched.");
        });

        if (ytApiReady) {
            attachWatchPagePlayer();
            attachInlinePlayers();
        }
    });
})();
