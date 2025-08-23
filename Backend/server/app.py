import os
import re
from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from serpapi import GoogleSearch

from flask import send_from_directory


load_dotenv()

app = Flask(__name__)
CORS(app)

SERP_KEY = os.getenv("SERPAPI_API_KEY")
DEFAULT_NUM = 10
API_LIMIT = int(os.getenv("API_LIMIT", 100))
api_usage = {"used": 0}


# Simple stopwords for token trimming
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
    # Build a LinkedIn‑centric dork, quoting phrases; filter out job pages
    parts = ["site:linkedin.com/in"]
    if job_title:
        parts.append(f'"{job_title.strip()}"')
    if location:
        parts.append(f'"{location.strip()}"')
    for s in skills:
        s = s.strip()
        if s:
            parts.append(f'"{s}"')
    # Exclude noisy paths
    parts.extend(["-jobs", "-job", "-company", "-companies", "-learning", "-pulse", "-school"])
    return " ".join(parts)


def build_weighted_keywords(job_title: str, skills: list[str], location: str, experience: str):
    # Phrases carry more weight than individual tokens
    weighted: list[tuple[str, float]] = []

    # Job title
    if job_title:
        jt = job_title.strip().lower()
        weighted.append((jt, 3.0))
        for t in _tokens(jt):
            weighted.append((t, 1.5))

    # Skills (phrases only)
    for s in skills:
        s = s.strip().lower()
        if s:
            weighted.append((s, 2.0))

    # Location
    if location:
        loc = location.strip().lower()
        weighted.append((loc, 1.5))
        for t in _tokens(loc):
            weighted.append((t, 1.0))

    # Experience (light weight; we also add patterns like "3 years")
    if experience:
        exp = experience.strip().lower()
        weighted.append((exp, 1.0))
        # Detect numbers and common seniority words
        years = re.findall(r"(\d+)\s*\+?\s*years?", exp)
        for y in years:
            weighted.append((f"{y} years", 1.0))
        for tag in ["junior", "mid", "senior", "lead", "principal"]:
            if tag in exp:
                weighted.append((tag, 1.0))

    # Deduplicate while keeping max weight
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
            # Fallback: token-level containment for multi-word phrases
            toks = kw.split()
            if len(toks) > 1 and all(t in text for t in toks):
                matched.add(kw)
                score += w

    pct = round((score / denom) * 100)
    return int(pct), sorted(matched)


@app.route("/api/health", methods=["GET"])
def health():
    return {"status": "ok"}


@app.route("/api/search", methods=["POST"])
def search():
    if not SERP_KEY:
        return jsonify({"error": "Missing SERPAPI_API_KEY"}), 400
    
    if api_usage["used"] >= API_LIMIT:
        return jsonify({"error": "API quota exceeded", "used": api_usage["used"], "limit": API_LIMIT}), 429

    api_usage["used"] += 1

    data = request.get_json(force=True) or {}
    job_title = data.get("job_title", "").strip()
    skills_raw = data.get("skills", [])
    if isinstance(skills_raw, str):
        skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
    else:
        skills = [str(s).strip() for s in skills_raw if str(s).strip()]
    location = data.get("location", "").strip()
    experience = data.get("experience", "").strip()
    num = int(data.get("num_results", DEFAULT_NUM))

    query = build_query(job_title, skills, location)
    weighted_keywords = build_weighted_keywords(job_title, skills, location, experience)

    params = {
        "engine": "google",
        "q": query,
        "num": max(10, min(num, 20)),  # Google returns 10 per page; SerpAPI paginates
        "hl": "en",
        "gl": "fr",  # geolocate results; adjust if needed
        "api_key": SERP_KEY,
    }

    try:
        search = GoogleSearch(params)
        results = search.get_dict()
        organic = results.get("organic_results", [])
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    items = []
    for r in organic:
        link = r.get("link")
        if not link:
            continue
        if not link.startswith("http"):
            continue
        u = link.lower()
        if "linkedin.com/in" not in u:
            continue
        if any(ex in u for ex in EXCLUDE_SUBSTRINGS):
            continue

        title = r.get("title")
        snippet = r.get("snippet")
        score, matched = score_result(title or "", snippet or "", weighted_keywords)
        items.append({
            "link": link,
            "title": title,
            "snippet": snippet,
            "score": score,
            "matched_keywords": matched,
        })

    # Sort by score desc, then title asc
    items.sort(key=lambda x: (-x["score"], x.get("title", "")))

    return jsonify({
        "query": query,
        "count": len(items),
        "results": items,
    })


@app.route('/')
@app.route('/<path:path>')
def spa(path='index.html'):
    dist_dir = os.path.join(os.path.dirname(__file__), '..', 'client', 'dist')
    if path != '' and os.path.exists(os.path.join(dist_dir, path)):
        return send_from_directory(dist_dir, path)
    return send_from_directory(dist_dir, 'index.html')

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5001))
    host = os.getenv("HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=True)