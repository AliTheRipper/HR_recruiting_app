import os
import re
import time
import unicodedata
import requests
from difflib import SequenceMatcher
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
from serpapi import GoogleSearch

# Optional PDF parsers
try:
    from pdfminer.high_level import extract_text as pdfminer_extract_text
except Exception:
    pdfminer_extract_text = None

try:
    import PyPDF2
except Exception:
    PyPDF2 = None

# ============================================================
# Environment & App
# ============================================================
load_dotenv()

SERP_KEY = os.getenv("SERPAPI_API_KEY", "").strip()
SERP_HL = os.getenv("SERPAPI_HL", "en")
SERP_GL = os.getenv("SERPAPI_GL", "us")

DEFAULT_NUM = int(os.getenv("DEFAULT_NUM_RESULTS", "12"))
USAGE_TTL   = int(os.getenv("USAGE_CACHE_TTL", "30"))

# Search budgeting (per request)
MAX_CALLS_PER_SEARCH = int(os.getenv("MAX_CALLS_PER_SEARCH", "8"))
MAX_PAGES_PER_QUERY  = int(os.getenv("MAX_PAGES_PER_QUERY", "2"))
EARLY_STOP_COVERAGE  = float(os.getenv("EARLY_STOP_COVERAGE", "0.85"))

# Parsing budgets
MAX_PDF_DOWNLOAD_MB  = float(os.getenv("MAX_PDF_DOWNLOAD_MB", "6"))
MAX_PARSE_PDFS       = int(os.getenv("MAX_PARSE_PDFS", "3"))
MAX_PARSE_GITHUB     = int(os.getenv("MAX_PARSE_GITHUB", "4"))

# Network timeouts
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "10"))

# GitHub API
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()

app = Flask(__name__, static_folder=None)
CORS(app)

DIST_DIR = os.path.join(os.path.dirname(__file__), "client", "dist")

# ============================================================
# Regexes & helpers
# ============================================================
PROFILE_LI_RE = re.compile(r'^https?://([a-z]{2,3}\.)?linkedin\.com/in/[^/?#]+/?$', re.IGNORECASE)
GITHUB_USER_RE = re.compile(r'^https?://(www\.)?github\.com/([^/]+)(?:/?|\?tab=\w+)?$', re.IGNORECASE)

STACK_USER_RE  = re.compile(r'^https?://(www\.)?stackoverflow\.com/users/\d+(/[^/?#]+)?/?$', re.IGNORECASE)  # not used for parsing in this file (only 3 sources requested)

EXCLUDE_LI = [
    "linkedin.com/jobs", "linkedin.com/job",
    "linkedin.com/company", "linkedin.com/companies",
    "linkedin.com/learning", "linkedin.com/salary",
    "linkedin.com/school", "linkedin.com/pulse",
]

STOPWORDS = set("a an and the of for to in on with at from by as is are be or not your you we our their".split())

EMAIL_RE = re.compile(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}', re.I)
PHONE_RE = re.compile(r'(?:(?:\+?\d{1,3}[\s\-\.])?(?:\(?\d{2,4}\)?[\s\-\.])?\d{3,4}[\s\-\.]\d{3,4})')

COMMON_SKILLS = [
    # extend as needed
    "python","java","javascript","typescript","c++","c#","go","rust","sql","nosql",
    "pandas","numpy","scikit-learn","tensorflow","pytorch","keras","nlp","computer vision",
    "azure","aws","gcp","docker","kubernetes","spark","hadoop","airflow",
    "html","css","react","vue","node","express","flask","django",
    "git","linux","bash","matlab","r",
    "data science","machine learning","deep learning","statistics","etl","mle","mlops"
]

def _tokens(s: str):
    if not s:
        return []
    s = s.lower()
    toks = re.findall(r"[a-z0-9+#.\-]+", s)
    return [t for t in toks if t not in STOPWORDS]

def normalize_text(s: str) -> str:
    s = (s or "")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()

def fuzzy_match(a: str, b: str) -> bool:
    return SequenceMatcher(None, a, b).ratio() >= 0.8

def build_weighted_keywords(job_title: str, skills: list, location: str, experience: str):
    weighted = []
    if job_title:
        jt = job_title.strip().lower()
        weighted.append((jt, 3.0))
        for t in _tokens(jt):
            weighted.append((t, 1.6))
    for s in skills:
        s = str(s).strip().lower()
        if s:
            weighted.append((s, 2.2))
    if location:
        loc = location.strip().lower()
        weighted.append((loc, 1.2))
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

def score_result(title: str, snippet: str, weighted_keywords):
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
            for token in text.split():
                if fuzzy_match(token, kw):
                    matched.add(kw)
                    score += w * 0.8
                    break

    pct = round((score / denom) * 100)
    return int(pct), sorted(matched)

def infer_locale(location: str):
    loc = (location or "").lower()
    if any(k in loc for k in ["france","lille","paris","lyon","marseille","bordeaux","toulouse"]):
        return ("fr","fr")
    if any(k in loc for k in ["spain","madrid","barcelona","valencia"]):
        return ("es","es")
    if any(k in loc for k in ["germany","berlin","munich","frankfurt","köln","cologne"]):
        return ("de","de")
    return (SERP_GL, SERP_HL)

# ============================================================
# Query builders (LinkedIn, GitHub, PDF)
# ============================================================
def q_phrase(t: str):
    if not t: return ""
    t = t.strip()
    return f'"{t}"' if " " in t else t

def build_queries_linkedin(job_title, skills, location, gl=None):
    tld = (gl or "").lower()
    sub = f"site:{tld}.linkedin.com/in" if tld in {"fr", "de", "es", "it", "uk"} else None
    base = f"(site:linkedin.com/in OR {sub})" if sub else "site:linkedin.com/in"
    excl = "-jobs -job -company -companies -learning -pulse -school"
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]
    return [
        " ".join([base, jt, loc] + qs[:2] + [excl]).strip(),   # strict
        " ".join([base, jt, loc] + qs + [excl]).strip(),       # medium
        " ".join([base, jt] + ([loc] if loc else []) + [excl]).strip(),  # broad
    ]

def build_queries_github(job_title, skills, location, gl=None):
    base, excl = "site:github.com", "-topics -issues -pulls -marketplace -search"
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]
    return [
        " ".join([base, jt, loc] + qs[:2] + [excl]).strip(),
        " ".join([base, jt, loc] + qs + [excl]).strip(),
        " ".join([base, jt] + ([loc] if loc else []) + [excl]).strip(),
    ]

def build_queries_pdf(job_title, skills, location, gl=None):
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]
    resume_kw = '("resume" OR "résumé" OR "cv" OR "curriculum vitae" OR "curriculum-vitae")'
    hosts = '(site:drive.google.com OR site:docs.google.com OR site:dropbox.com OR site:onedrive.live.com OR site:docdro.id)'
    excl = "-job -jobs -template -sample -samples -example -examples -modele -modèle -template-cv"
    arr = [
        " ".join(["filetype:pdf", resume_kw, jt, loc] + qs[:2] + [excl]).strip(),
        " ".join(["filetype:pdf", resume_kw, jt, loc] + qs + [excl]).strip(),
        " ".join(["filetype:pdf", resume_kw, jt] + ([loc] if loc else []) + [excl]).strip(),
        " ".join([hosts, resume_kw, jt, loc] + qs[:2] + [excl]).strip(),
        " ".join([hosts, resume_kw, jt, loc] + qs + [excl]).strip(),
    ]
    if (gl or "").lower() == "fr":
        arr.append(" ".join(["filetype:pdf", resume_kw, "site:*.fr", jt, loc] + qs[:1] + [excl]).strip())
    return arr

QUERY_BUILDERS = {
    "linkedin": build_queries_linkedin,
    "github":   build_queries_github,
    "pdf":      build_queries_pdf,
}

SOURCE_BOOST = {"pdf": 12, "github": 6, "linkedin": 0}

def fetch_page(query: str, gl: str, hl: str, start: int, api_key: str):
    params = {"engine": "google", "q": query, "gl": gl, "hl": hl, "start": start, "num": 10, "api_key": api_key}
    return GoogleSearch(params).get_dict().get("organic_results", [])

def is_pdfish(url: str, title: str):
    if not url: return False
    u = url.lower().split("?")[0]
    if u.endswith(".pdf") or u.endswith(".doc") or u.endswith(".docx"):
        return True
    hosty = any(h in u for h in ["drive.google.com", "docs.google.com", "dropbox.com", "onedrive.live.com", "docdro.id"])
    hinty = any(k in (url.lower() + " " + (title or "").lower()) for k in ["resume","résumé","cv","curriculum"])
    if hosty and hinty:
        return True
    if any(k in u for k in ["/cv", "/resume", "-cv", "-resume", "cv_", "resume_"]):
        return True
    return False

# ============================================================
# SerpAPI usage caching
# ============================================================
_usage_cache = {"data": None, "ts": 0}

def get_serpapi_usage():
    now = time.time()
    if _usage_cache["data"] and (now - _usage_cache["ts"] < USAGE_TTL):
        return _usage_cache["data"]
    if not SERP_KEY:
        return {"used": 0, "limit": 0, "remaining": 0, "hourly_used": 0, "hourly_limit": 0}
    r = requests.get("https://serpapi.com/account.json", params={"api_key": SERP_KEY}, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    j = r.json()
    limit_month = int(j.get("searches_per_month") or 0)
    remaining   = int(j.get("total_searches_left", j.get("plan_searches_left") or 0))
    used        = j.get("this_month_usage", j.get("this_month_searches"))
    try:
        used = int(used)
    except Exception:
        used = (limit_month - remaining) if limit_month else 0
    hour_used  = int(j.get("last_hour_searches") or 0)
    hour_limit = int(j.get("account_rate_limit_per_hour") or 0)
    data = {"used": used, "limit": limit_month, "remaining": remaining, "hourly_used": hour_used, "hourly_limit": hour_limit}
    _usage_cache["data"], _usage_cache["ts"] = data, now
    return data

# ============================================================
# Parsers (GitHub API, PDF text, LinkedIn snippet)
# ============================================================
def parse_linkedin_from_snippet(title: str, snippet: str):
    """Heuristic parse from Google result (we do NOT scrape LinkedIn pages)."""
    text = f"{title or ''} | {snippet or ''}"
    # name guess = tokens before ' - ' or ' | ' in title
    name = None
    if title:
        for sep in [" - ", " | "]:
            if sep in title:
                name = title.split(sep)[0].strip()
                break
        if not name and "linkedin" not in title.lower():
            name = title.strip()
    # simple location guess
    loc_match = re.search(r"(?:based in|from)\s+([A-Za-zÀ-ÿ\s\-]+)", snippet or "", re.I)
    loc = loc_match.group(1).strip() if loc_match else None
    return {"name_guess": name, "location_guess": loc}

def gh_headers():
    h = {"Accept": "application/vnd.github+json", "User-Agent": "hr-recruit-app"}
    if GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return h

def parse_github(link: str):
    """Use GitHub API to enrich user profiles (name, bio, location, top languages)."""
    m = GITHUB_USER_RE.match(link or "")
    if not m:
        return {}
    username = m.group(2)

    user = {}
    try:
        r = requests.get(f"https://api.github.com/users/{username}", headers=gh_headers(), timeout=HTTP_TIMEOUT)
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        user = r.json()
    except Exception:
        return {}

    # basic fields
    parsed = {
        "github_username": username,
        "name": user.get("name"),
        "bio": user.get("bio"),
        "location": user.get("location"),
        "blog": user.get("blog"),
        "company": user.get("company"),
        "public_repos": user.get("public_repos"),
        "followers": user.get("followers"),
        "following": user.get("following"),
    }

    # compute top languages quickly (scan up to 20 repos)
    langs = {}
    try:
        r = requests.get(f"https://api.github.com/users/{username}/repos?per_page=50&sort=updated",
                         headers=gh_headers(), timeout=HTTP_TIMEOUT)
        if r.ok:
            repos = r.json()[:20]
            for repo in repos:
                lang = repo.get("language")
                if lang:
                    langs[lang] = langs.get(lang, 0) + 1
    except Exception:
        pass
    parsed["top_languages"] = sorted(langs, key=langs.get, reverse=True)[:5]
    return parsed

def download_pdf_text(url: str) -> str:
    """Download and extract text. Try pdfminer first, fall back to PyPDF2."""
    try:
        with requests.get(url, stream=True, timeout=HTTP_TIMEOUT) as r:
            r.raise_for_status()
            # size guard
            total = 0
            chunks = []
            for chunk in r.iter_content(chunk_size=8192):
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PDF_DOWNLOAD_MB * 1024 * 1024:
                    break
                chunks.append(chunk)
            data = b"".join(chunks)
    except Exception:
        return ""

    # save temp
    tmp_path = os.path.join("/tmp", f"cv_{int(time.time()*1000)}.pdf")
    try:
        with open(tmp_path, "wb") as f:
            f.write(data)
    except Exception:
        return ""

    text = ""
    try:
        if pdfminer_extract_text:
            text = pdfminer_extract_text(tmp_path) or ""
        elif PyPDF2:
            with open(tmp_path, "rb") as f:
                reader = PyPDF2.PdfReader(f)
                for page in reader.pages[:30]:
                    try:
                        text += page.extract_text() or ""
                    except Exception:
                        pass
        else:
            text = ""
    except Exception:
        text = ""

    try:
        os.remove(tmp_path)
    except Exception:
        pass

    return text or ""

def parse_pdf_text(text: str, skills: list):
    """Extract emails, phones, and skill hits from PDF text."""
    if not text:
        return {}
    emails = sorted(set(m.group(0) for m in EMAIL_RE.finditer(text)))
    phones = sorted(set(m.group(0) for m in PHONE_RE.finditer(text)))
    text_lc = normalize_text(text)
    skill_hits = sorted({s for s in skills if s and s.lower() in text_lc})
    # naive name guess: first line(s)
    first_lines = [l.strip() for l in text.splitlines()[:5] if l.strip()]
    name_guess = first_lines[0] if first_lines else None
    return {
        "emails": emails[:5],
        "phones": phones[:5],
        "skills_found": skill_hits[:20],
        "name_guess": name_guess,
        "chars": len(text),
    }

# ============================================================
# Routes
# ============================================================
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

    # Quota guard
    try:
        info = get_serpapi_usage()
    except Exception as e:
        return jsonify({"error": f"Could not verify SerpAPI usage: {e}"}), 502
    if info["remaining"] <= 0:
        return jsonify({"error": "API quota exceeded (monthly)", "usage": info}), 429
    if info["hourly_limit"] and info["hourly_used"] >= info["hourly_limit"]:
        return jsonify({"error": "Hourly throughput limit reached", "usage": info}), 429

    # Parse body
    data = request.get_json(force=True) or {}
    job_title = str(data.get("job_title", "")).strip()
    skills_raw = data.get("skills", [])
    skills = [s.strip() for s in (skills_raw.split(",") if isinstance(skills_raw, str) else skills_raw) if str(s).strip()]
    location = str(data.get("location", "")).strip()
    experience = str(data.get("experience", "")).strip()
    num = int(data.get("num_results", DEFAULT_NUM))
    num = max(6, min(num, 36))

    # we only use the three sources requested
    sources = ["linkedin", "github", "pdf"]

    gl, hl = infer_locale(location)
    kw = build_weighted_keywords(job_title, skills, location, experience)

    desired = num
    budget  = min(MAX_CALLS_PER_SEARCH, max(3, info.get("remaining", 10)))
    api_calls = 0
    raw_hits, seen_links, all_queries = [], set(), []

    def need_more():
        return len(raw_hits) < max(3, int(desired * EARLY_STOP_COVERAGE))

    # Build queries per source
    source_queries = {}
    for src in sources:
        builder = QUERY_BUILDERS[src]
        qs = builder(job_title, skills, location, gl)
        source_queries[src] = qs
        all_queries += [f"[{src}] {qv}" for qv in qs]

    # Seed pass: give each source 1 call (first query, first page)
    for src, queries in source_queries.items():
        if api_calls >= budget or not need_more():
            break
        if not queries:
            continue
        qv = queries[0]
        try:
            page = fetch_page(qv, gl, hl, start=0, api_key=SERP_KEY)
        except Exception:
            continue
        api_calls += 1

        for r in page or []:
            link = r.get("link") or ""
            title = r.get("title", "") or ""
            snippet = r.get("snippet", "") or ""
            if link in seen_links:
                continue
            lcl = link.lower()

            ok = True
            if src == "linkedin":
                ok = PROFILE_LI_RE.match(link) and not any(x in lcl for x in EXCLUDE_LI)
            elif src == "github":
                ok = (GITHUB_USER_RE.match(link) or re.match(r'^https?://(www\.)?github\.com/[^/]+/[^/]+', link, re.I))
            elif src == "pdf":
                ok = is_pdfish(link, title)
            if not ok:
                continue
            seen_links.add(link)
            raw_hits.append({"source": src, "link": link, "title": title, "snippet": snippet})

    # Adaptive pass: continue per source with remaining queries/pages
    for src, queries in source_queries.items():
        if api_calls >= budget or not need_more():
            break
        if not queries:
            continue
        for qi, qv in enumerate(queries):
            if api_calls >= budget or not need_more():
                break
            start = 10 if qi == 0 else 0  # we already fetched start=0 for qi=0
            while start < (MAX_PAGES_PER_QUERY * 10):
                if api_calls >= budget or not need_more():
                    break
                try:
                    page = fetch_page(qv, gl, hl, start=start, api_key=SERP_KEY)
                except Exception:
                    break
                api_calls += 1
                if not page:
                    break
                for r in page:
                    link = r.get("link") or ""
                    title = r.get("title", "") or ""
                    snippet = r.get("snippet", "") or ""
                    if link in seen_links:
                        continue
                    lcl = link.lower()
                    ok = True
                    if src == "linkedin":
                        ok = PROFILE_LI_RE.match(link) and not any(x in lcl for x in EXCLUDE_LI)
                    elif src == "github":
                        ok = (GITHUB_USER_RE.match(link) or re.match(r'^https?://(www\.)?github\.com/[^/]+/[^/]+', link, re.I))
                    elif src == "pdf":
                        ok = is_pdfish(link, title)
                    if not ok:
                        continue
                    seen_links.add(link)
                    raw_hits.append({"source": src, "link": link, "title": title, "snippet": snippet})
                start += 10

    # ---------- Filter + score ----------
    items = []
    for r in raw_hits:
        src = r["source"]
        title = r["title"]
        snippet = r["snippet"]
        link = r["link"]

        score, matched = score_result(title, snippet, kw)
        score = min(100, score + SOURCE_BOOST.get(src, 0))

        parsed = {}
        items.append({
            "source": src,
            "link": link,
            "title": title,
            "snippet": snippet,
            "score": score,
            "matched_keywords": matched,
            "parsed": parsed,  # will fill below
        })

    # ---------- Parse phase (GitHub & PDF; LinkedIn from snippet) ----------
    # Limit parsing to avoid long requests
    parsed_pdf = 0
    parsed_gh  = 0

    for it in items:
        src = it["source"]
        link = it["link"]
        title = it["title"]
        snippet = it["snippet"]

        if src == "linkedin":
            it["parsed"] = parse_linkedin_from_snippet(title, snippet)

        elif src == "github" and parsed_gh < MAX_PARSE_GITHUB:
            it["parsed"] = parse_github(link)
            parsed_gh += 1

        elif src == "pdf" and parsed_pdf < MAX_PARSE_PDFS:
            # download and parse text
            text = download_pdf_text(link)
            if text:
                it["parsed"] = parse_pdf_text(text, skills or COMMON_SKILLS)
            else:
                it["parsed"] = {"error": "Could not extract text"}
            parsed_pdf += 1

    # Sort: score desc, then source preference
    order_bias = {"pdf": 0, "github": 1, "linkedin": 2}
    items.sort(key=lambda x: (-(x["score"]), order_bias.get(x["source"], 9), x.get("title","")))
    items = items[:num]

    # ---------- Return + fresh usage ----------
    _usage_cache["ts"] = 0
    try:
        usage_now = get_serpapi_usage()
    except Exception:
        usage_now = info

    return jsonify({
        "count": len(items),
        "results": items,
        "usage": usage_now,
        "gl": gl, "hl": hl,
        "sources": sources,
        "api_calls": api_calls
    })

# ============================================================
# Serve built SPA if present
# ============================================================
def _dist_exists():
    return os.path.isdir(DIST_DIR) and os.path.isfile(os.path.join(DIST_DIR, "index.html"))

if _dist_exists():
    @app.route("/")
    @app.route("/<path:path>")
    def spa(path: str = "index.html"):
        full_path = os.path.join(DIST_DIR, path)
        if path and os.path.exists(full_path):
            return send_from_directory(DIST_DIR, path)
        return send_from_directory(DIST_DIR, "index.html")

# ============================================================
# Entrypoint
# ============================================================
if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5001"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    print(f"Starting Flask on {host}:{port}")
    print(f"SERPAPI_HL={SERP_HL} SERPAPI_GL={SERP_GL}")
    print("Serving SPA from:", DIST_DIR if _dist_exists() else "(not found, API only)")
    app.run(host=host, port=port, debug=debug)
