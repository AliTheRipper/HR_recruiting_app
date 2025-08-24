import os
import re
import time
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
from serpapi import GoogleSearch

# ------------------------------------------------------------
# Env & App
# ------------------------------------------------------------
load_dotenv()

SERP_KEY = os.getenv("SERPAPI_API_KEY", "").strip()
SERP_HL = os.getenv("SERPAPI_HL", "en")     # UI lang for Google
SERP_GL = os.getenv("SERPAPI_GL", "us")     # Geolocation (country): e.g., "fr"
DEFAULT_NUM = int(os.getenv("DEFAULT_NUM_RESULTS", "10"))
USAGE_TTL = int(os.getenv("USAGE_CACHE_TTL", "30"))  # seconds to cache account usage

app = Flask(__name__, static_folder=None)
CORS(app)

# Where the built Vue app lives after `npm run build`
# In Docker we copy frontend to: server/client/dist
DIST_DIR = os.path.join(os.path.dirname(__file__), "client", "dist")

# ------------------------------------------------------------
# Helpers: tokenization, query building, scoring
# ------------------------------------------------------------
STOPWORDS = set(
    "a an and the of for to in on with at from by as is are be or not your you we our their".split()
)

EXCLUDE_SUBSTRINGS = [
    "linkedin.com/jobs",
    "linkedin.com/job",
    "linkedin.com/company",
    "linkedin.com/companies",
    "linkedin.com/learning",
    "linkedin.com/salary",
    "linkedin.com/school",
    "linkedin.com/pulse",
]


def _tokens(s: str):
    if not s:
        return []
    s = s.lower()
    toks = re.findall(r"[a-z0-9+#.\-]+", s)
    return [t for t in toks if t not in STOPWORDS]


def build_query(job_title: str, skills: list[str], location: str) -> str:
    parts = ["site:linkedin.com/in"]
    if job_title:
        parts.append(f"\"{job_title.strip()}\"")
    if location:
        parts.append(f"\"{location.strip()}\"")
    for s in skills:
        s = s.strip()
        if s:
            parts.append(f"\"{s}\"")
    # Exclude noisy LinkedIn areas
    parts.extend(["-jobs", "-job", "-company", "-companies", "-learning", "-pulse", "-school"])
    return " ".join(parts)


def build_weighted_keywords(job_title: str, skills: list[str], location: str, experience: str):
    weighted: list[tuple[str, float]] = []

    if job_title:
        jt = job_title.strip().lower()
        weighted.append((jt, 3.0))
        for t in _tokens(jt):
            weighted.append((t, 1.5))

    for s in skills:
        s = s.strip().lower()
        if s:
            weighted.append((s, 2.0))

    if location:
        loc = location.strip().lower()
        weighted.append((loc, 1.5))
        for t in _tokens(loc):
            weighted.append((t, 1.0))

    if experience:
        exp = experience.strip().lower()
        weighted.append((exp, 1.0))
        years = re.findall(r"(\d+)\s*\+?\s*years?", exp)
        for y in years:
            weighted.append((f"{y} years", 1.0))
        for tag in ["junior", "mid", "senior", "lead", "principal"]:
            if tag in exp:
                weighted.append((tag, 1.0))

    memo = {}
    for k, w in weighted:
        memo[k] = max(w, memo.get(k, 0))
    return list(memo.items())


def score_result(title: str, snippet: str, weighted_keywords: list[tuple[str, float]]):
    text = f"{title or ''} {snippet or ''}".lower()
    matched = set()
    score = 0.0
    denom = sum(w for _, w in weighted_keywords) or 1.0

    for kw, w in weighted_keywords:
        if not kw:
            continue
        if kw in text:
            matched.add(kw)
            score += w
        else:
            toks = kw.split()
            if len(toks) > 1 and all(t in text for t in toks):
                matched.add(kw)
                score += w

    pct = round((score / denom) * 100)
    return int(pct), sorted(matched)


# ------------------------------------------------------------
# Live SerpAPI usage (Account API) with tiny cache
# ------------------------------------------------------------
_usage_cache = {"data": None, "ts": 0}


def get_serpapi_usage():
    """
    Fetch real usage/limits for the current SERPAPI_API_KEY.
    This call is free and doesn't count toward your searches.
    Returns dict: {used, limit, remaining, hourly_used, hourly_limit}
    """
    now = time.time()
    if _usage_cache["data"] and (now - _usage_cache["ts"] < USAGE_TTL):
        return _usage_cache["data"]

    if not SERP_KEY:
        return {"used": 0, "limit": 0, "remaining": 0, "hourly_used": 0, "hourly_limit": 0}

    r = requests.get("https://serpapi.com/account.json", params={"api_key": SERP_KEY}, timeout=10)
    r.raise_for_status()
    j = r.json()

    limit_month = int(j.get("searches_per_month") or 0)
    # Some accounts expose total_searches_left, others plan_searches_left
    remaining = int(j.get("total_searches_left", j.get("plan_searches_left") or 0))
    used_month = j.get("this_month_usage", j.get("this_month_searches"))
    try:
        used_month = int(used_month)
    except Exception:
        used_month = (limit_month - remaining) if limit_month else 0
    hour_used = int(j.get("last_hour_searches") or 0)
    hour_limit = int(j.get("account_rate_limit_per_hour") or 0)

    data = {
        "used": used_month,
        "limit": limit_month,
        "remaining": remaining,
        "hourly_used": hour_used,
        "hourly_limit": hour_limit,
    }
    _usage_cache["data"], _usage_cache["ts"] = data, now
    return data


# ------------------------------------------------------------
# Routes
# ------------------------------------------------------------
@app.route("/api/health", methods=["GET"])
def health():
    return {"status": "ok", "serpapi_key_loaded": bool(SERP_KEY)}


@app.route("/api/usage", methods=["GET"])
def usage():
    try:
        return get_serpapi_usage(), 200
    except requests.HTTPError as e:
        return {"error": f"SerpAPI account call failed: {e}"}, 502
    except Exception as e:
        return {"error": str(e)}, 500


@app.route("/api/search", methods=["POST"])
def search():
    if not SERP_KEY:
        return jsonify({"error": "Missing SERPAPI_API_KEY"}), 400

    # ---------- Quota guard (monthly + hourly) ----------
    try:
        info = get_serpapi_usage()
    except Exception as e:
        # Be safe: if account lookup fails, block to avoid unpredictable 429s
        return jsonify({"error": f"Could not verify SerpAPI usage: {e}"}), 502

    if info["remaining"] <= 0:
        return jsonify({
            "error": "API quota exceeded (monthly)",
            "usage": info,   # let frontend refresh the bar on error
        }), 429

    if info["hourly_limit"] and info["hourly_used"] >= info["hourly_limit"]:
        return jsonify({
            "error": "Hourly throughput limit reached",
            "usage": info,
        }), 429

    # ---------- Parse request body ----------
    data = request.get_json(force=True) or {}
    job_title = str(data.get("job_title", "")).strip()
    skills_raw = data.get("skills", [])
    if isinstance(skills_raw, str):
        skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
    else:
        skills = [str(s).strip() for s in skills_raw if str(s).strip()]
    location = str(data.get("location", "")).strip()
    experience = str(data.get("experience", "")).strip()
    num = int(data.get("num_results", DEFAULT_NUM))
    num = max(10, min(num, 20))  # Google typically returns 10 per page

    query = build_query(job_title, skills, location)
    weighted_keywords = build_weighted_keywords(job_title, skills, location, experience)

    params = {
        "engine": "google",
        "q": query,
        "num": num,
        "hl": SERP_HL,
        "gl": SERP_GL,
        "api_key": SERP_KEY,
    }

    # ---------- Execute search ----------
    try:
        results = GoogleSearch(params).get_dict()
        organic = results.get("organic_results", [])
    except Exception as e:
        return jsonify({"error": f"SerpAPI search failed: {e}"}), 500

    # ---------- Filter + score ----------
    items = []
    for r in organic:
        link = r.get("link")
        if not link or not link.startswith("http"):
            continue
        u = link.lower()
        if "linkedin.com/in" not in u:
            continue
        if any(ex in u for ex in EXCLUDE_SUBSTRINGS):
            continue

        title = r.get("title", "")
        snippet = r.get("snippet", "")
        score, matched = score_result(title, snippet, weighted_keywords)
        items.append({
            "link": link,
            "title": title,
            "snippet": snippet,
            "score": score,
            "matched_keywords": matched,
        })

    items.sort(key=lambda x: (-x["score"], x.get("title", "")))

    # ---------- Return results + fresh usage ----------
    _usage_cache["ts"] = 0  # invalidate cache
    try:
        usage_now = get_serpapi_usage()
    except Exception:
        usage_now = info  # fallback to pre-search snapshot

    return jsonify({
        "query": query,
        "count": len(items),
        "results": items,
        "usage": usage_now,   # frontend updates immediately
    })


# ------------------------------------------------------------
# Optional: Serve the built Vue SPA if present
# ------------------------------------------------------------
def _dist_exists():
    return os.path.isdir(DIST_DIR) and os.path.isfile(os.path.join(DIST_DIR, "index.html"))


if _dist_exists():
    @app.route("/")
    @app.route("/<path:path>")
    def spa(path: str = "index.html"):
        # Serve static files from client/dist; fall back to index.html for SPA routing
        full_path = os.path.join(DIST_DIR, path)
        if path and os.path.exists(full_path):
            return send_from_directory(DIST_DIR, path)
        return send_from_directory(DIST_DIR, "index.html")


# ------------------------------------------------------------
# Entrypoint
# ------------------------------------------------------------
if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5001"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    print(f"Starting Flask on {host}:{port}")
    print(f"SERPAPI_HL={SERP_HL} SERPAPI_GL={SERP_GL}")
    print("Serving SPA from:", DIST_DIR if _dist_exists() else "(not found, API only)")
    app.run(host=host, port=port, debug=debug)
