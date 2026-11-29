import time
import requests
import yt_dlp
from flask import Flask, request, jsonify, Response, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder="static", static_url_path="/static")
CORS(app)

CACHE = {}  # (id, mode) -> (url, headers, expiry)

# Shudhu direct https stream (HLS/DASH na), jate proxy kora jay
FORMATS = {
    "audio": "bestaudio[protocol=https][ext=m4a]/bestaudio[protocol=https]",
    "video": "best[protocol=https][height<=720][ext=mp4]/best[protocol=https][height<=720]",
}

CLIENT_SETS = [
    ["web_safari"],
    ["tv"],
    ["mweb"],
    ["android_vr"],
    ["web"],
    ["ios"],
]


def search_yt(query, n=20, min_d=0, max_d=None):
    opts = {"quiet": True, "extract_flat": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    out = []
    for e in info.get("entries", []):
        if not e or not e.get("id"):
            continue
        d = e.get("duration")
        if d is not None and (d < min_d or (max_d and d > max_d)):
            continue
        out.append({
            "id": e["id"],
            "title": e.get("title", ""),
            "artist": e.get("uploader") or e.get("channel") or "",
            "duration": d,
            "thumb": f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg",
        })
    return out


def resolve(video_id, mode):
    key = (video_id, mode)
    hit = CACHE.get(key)
    if hit and hit[2] > time.time():
        return hit[0], hit[1]

    page = f"https://www.youtube.com/watch?v={video_id}"
    last = None
    for clients in CLIENT_SETS:
        opts = {
            "quiet": True,
            "noplaylist": True,
            "format": FORMATS[mode],
            "extractor_args": {"youtube": {"player_client": clients}},
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(page, download=False)
            url = info.get("url")
            if not url:
                raise Exception("no direct url")
            headers = info.get("http_headers", {})
            CACHE[key] = (url, headers, time.time() + 1800)
            print("CLIENT OK:", clients, flush=True)
            return url, headers
        except Exception as e:
            last = e
            print("CLIENT FAIL:", clients, str(e)[:300], flush=True)
    raise last


@app.route("/")
def home():
    return send_from_directory("static", "index.html")


@app.route("/health")
def health():
    return "ok"


@app.route("/api/trending")
def trending():
    try:
        return jsonify(
            search_yt("new songs 2026 official music video", 40, 120, 420)[:25]
        )
    except Exception as e:
        print("TRENDING ERROR:", repr(e), flush=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/search")
def search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    try:
        return jsonify(search_yt(q))
    except Exception as e:
        print("SEARCH ERROR:", repr(e), flush=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/stream")
def stream():
    vid = request.args.get("id", "")
    mode = request.args.get("mode", "audio")
    if not vid or mode not in FORMATS:
        return "bad request", 400
    try:
        url, headers = resolve(vid, mode)
        h = dict(headers)
        if request.headers.get("Range"):
            h["Range"] = request.headers["Range"]
        r = requests.get(url, headers=h, stream=True, timeout=20)
    except Exception as e:
        CACHE.pop((vid, mode), None)
        print("STREAM ERROR:", repr(e), flush=True)
        return f"stream error: {e}", 502

    if r.status_code >= 400:
        CACHE.pop((vid, mode), None)
        print("UPSTREAM STATUS:", r.status_code, flush=True)
        return f"upstream {r.status_code}", 502

    keep = ["Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"]
    out = {k: r.headers[k] for k in keep if k in r.headers}
    return Response(r.iter_content(64 * 1024), status=r.status_code, headers=out)