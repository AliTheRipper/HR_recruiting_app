import os
import re
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
from serpapi import GoogleSearch

# ================== Config ==================
load_dotenv()

SERP_KEY = os.getenv("SERPAPI_API_KEY", "").strip()

# Fixed French locale (as requested earlier)
SERP_GL = os.getenv("SERPAPI_GL", "fr")
SERP_HL = os.getenv("SERPAPI_HL", "fr")

# Small, predictable cost
MAX_CALLS_PER_SEARCH = int(os.getenv("MAX_CALLS_PER_SEARCH", "5"))

DEFAULT_NUM_RESULTS = int(os.getenv("DEFAULT_NUM_RESULTS", "12"))
MAX_RESULTS_HARD = 40

# Scoring knobs
SKILL_SCORE_CAP = int(os.getenv("SKILL_SCORE_CAP", "4"))  # cap #skills that count in score
SOURCE_BONUS_PERCENT = {  # small percentage nudges AFTER normalization
    "linkedin": 8,   # prefer LinkedIn
    "github": 3,
    "pdf": -5,       # gently demote PDFs
}

# Limit how many PDFs in the final list
PDF_MAX_SHARE = float(os.getenv("PDF_MAX_SHARE", "0.4"))  # 40% of requested results

app = Flask(__name__, static_folder=None)
CORS(app)

DIST_DIR = os.path.join(os.path.dirname(__file__), "client", "dist")

# ================== URL filters ==================
PROFILE_LI_RE = re.compile(r"^https?://([a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?$", re.I)
GITHUB_USER_RE = re.compile(r"^https?://(www\.)?github\.com/[^/]+(?:/?|\?tab=\w+)$", re.I)
GITHUB_REPO_RE = re.compile(r"^https?://(www\.)?github\.com/[^/]+/[^/]+", re.I)

EXCLUDE_LI = ("linkedin.com/jobs", "linkedin.com/company", "linkedin.com/companies",
              "linkedin.com/learning", "linkedin.com/pulse", "linkedin.com/school")
EXCLUDE_GH = ("github.com/topics", "github.com/issues", "github.com/pulls",
              "github.com/marketplace", "github.com/search")

PDF_TEMPLATE_HINTS = ("template", "sample", "examples", "modele", "modèle", "template-cv")

# ================== Helpers ==================
def q_phrase(t: str) -> str:
    if not t: return ""
    t = t.strip()
    return f"\"{t}\"" if " " in t else t

def tokens(s: str):
    return re.findall(r"[a-z0-9+#.\-]+", (s or "").lower())

def fetch_page(query: str, gl: str, hl: str, start: int, api_key: str):
    params = {"engine": "google", "q": query, "gl": gl, "hl": hl, "start": start, "num": 10, "api_key": api_key}
    return GoogleSearch(params).get_dict().get("organic_results", []) or []

# ---- Experience parsing & signals ----
SENIORITY_LEVELS = {
    1: {"junior", "jr"},
    2: {"mid", "intermediate", "confirmé", "confirme", "middle"},
    3: {"senior", "sr", "senior(e)"},
    4: {"lead", "principal", "staff", "chef"},
}

def parse_required_experience(exp_str: str):
    exp = (exp_str or "").lower()
    m = re.search(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?|yoe|ans?)", exp)
    years_required = int(m.group(1)) if m else None

    level_required = None
    for lvl, words in SENIORITY_LEVELS.items():
        if any(w in exp for w in words):
            level_required = lvl
            break
    return years_required, level_required

def find_years_in_text(text: str) -> list[int]:
    yrs = []
    for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?|yoe|ans?)", text):
        try: yrs.append(int(m.group(1)))
        except: pass
    return yrs

def find_seniority_in_text(text: str) -> int | None:
    best = None
    for lvl, words in SENIORITY_LEVELS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
            best = max(best or lvl, lvl)
    return best

# ---- PDF helpers (fallbacks; NO HEAD) ----
def is_pdf_link(url: str) -> bool:
    u = (url or "").lower().split("?")[0]
    return u.endswith(".pdf") or u.endswith(".doc") or u.endswith(".docx")

def is_pdf_like(url: str, title: str) -> bool:
    """Accept true .pdf OR common hosts with explicit CV hints in URL/title."""
    if is_pdf_link(url):
        return True
    u = (url or "").lower()
    t = (title or "").lower()
    if any(h in u for h in ["drive.google.com", "docs.google.com", "dropbox.com", "onedrive.live.com", "docdro.id"]):
        if any(k in u or k in t for k in ["resume", "résumé", "cv", "curriculum", "curriculum-vitae"]):
            return True
    if any(k in u for k in ["/cv", "/resume", "cv_", "resume_", "-cv", "-resume"]):
        return True
    return False

# ================== Query builders (3 sources) ==================
def build_queries_linkedin(job_title, skills, location):
    base = "site:linkedin.com/in"
    excl = "-jobs -job -company -companies -learning -pulse -school"
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]

    strict = " ".join([base, jt, loc] + qs[:2] + [excl]).strip()
    broad  = " ".join([base, jt] + ([loc] if loc else []) + [excl]).strip()
    return [q for q in (strict, broad) if q and q != base]

def build_queries_pdf(job_title, skills, location):
    resume_kw = '("resume" OR "résumé" OR "cv" OR "curriculum vitae" OR "curriculum-vitae")'
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]
    excl = "-job -jobs -template -sample -samples -example -examples -modele -modèle -template-cv"

    # Keep precise queries only (drop broad_pdf to reduce PDF flood)
    strict_pdf = " ".join(["filetype:pdf", resume_kw, jt, loc] + qs[:2] + [excl]).strip()
    hosts = "(site:drive.google.com OR site:docs.google.com OR site:dropbox.com OR site:onedrive.live.com OR site:docdro.id)"
    host_fallback = " ".join([hosts, resume_kw, jt, loc] + qs[:1] + [excl]).strip()

    return [strict_pdf, host_fallback]

def build_queries_github(job_title, skills, location):
    base, excl = "site:github.com", "-topics -issues -pulls -marketplace -search"
    jt, loc = q_phrase(job_title), q_phrase(location)
    qs = [q_phrase(s) for s in skills if s]
    strict = " ".join([base, jt, loc] + qs[:2] + [excl]).strip()
    broad  = " ".join([base, jt] + ([loc] if loc else []) + [excl]).strip()
    return [strict, broad]

QUERY_BUILDERS = {
    "linkedin": build_queries_linkedin,
    "pdf": build_queries_pdf,
    "github": build_queries_github,
}

# ================== Usage (no cache) ==================
def get_serpapi_usage_now():
    if not SERP_KEY:
        return {"used": 0, "limit": 0, "remaining": 0, "hourly_used": 0, "hourly_limit": 0}
    r = requests.get("https://serpapi.com/account.json", params={"api_key": SERP_KEY}, timeout=10)
    r.raise_for_status()
    j = r.json()
    limit_month = int(j.get("searches_per_month") or 0)
    remaining = int(j.get("total_searches_left", j.get("plan_searches_left") or 0))
    used = j.get("this_month_usage", j.get("this_month_searches"))
    try: used = int(used)
    except: used = (limit_month - remaining) if limit_month else 0
    hour_used = int(j.get("last_hour_searches") or 0)
    hour_limit = int(j.get("account_rate_limit_per_hour") or 0)
    return {"used": used, "limit": limit_month, "remaining": remaining,
            "hourly_used": hour_used, "hourly_limit": hour_limit}

# ================== Scoring (true percentage) ==================
def compute_percent_score(title: str, snippet: str, job_title: str, skills: list, location: str, experience: str, source: str):
    """
    Percent = base_points / max_points_for_this_query * 100
      base_points:
        +30% bucket: exact job title phrase (3 pts)
        +cap(SKILL_SCORE_CAP) * 1 pt for skills
        +1 pt if any location token appears
        +2 pts if text shows >= required years
        +2 pts if text shows seniority >= required
      Then apply small source bonus in PERCENT (LI +8, GH +3, PDF -5), clamp 0..100.
    """
    text = f"{title or ''} {snippet or ''}".lower()

    # Define point scheme
    pts_jt = 3
    pts_skill = 1
    pts_loc = 1
    pts_years = 2
    pts_level = 2

    # Compute denominator based on user input (so % feels right even with many skills)
    max_points = 0
    if (job_title or "").strip():
        max_points += pts_jt
    skills_considered = [s for s in skills if s and s.strip().lower()]
    max_points += min(len(skills_considered), SKILL_SCORE_CAP) * pts_skill
    if (location or "").strip():
        max_points += pts_loc
    years_req, level_req = parse_required_experience(experience or "")
    if years_req: max_points += pts_years
    if level_req: max_points += pts_level
    if max_points == 0:
        max_points = 1  # avoid div/0; will be normalized below

    # Collect base points
    base = 0
    matched = []

    jt = (job_title or "").strip().lower()
    if jt and jt in text:
        base += pts_jt
        matched.append(jt)

    for s in skills_considered[:SKILL_SCORE_CAP]:
        sv = s.strip().lower()
        if sv and sv in text:
            base += pts_skill
            matched.append(sv)

    loc_tokens = tokens(location or "")
    if loc_tokens and any(tok in text for tok in loc_tokens):
        base += pts_loc
        matched.extend(loc_tokens)

    if years_req:
        years_found = find_years_in_text(text)
        if any(y >= years_req for y in years_found):
            base += pts_years
            matched.append(f">={years_req}y")
    if level_req:
        level_found = find_seniority_in_text(text)
        if level_found and level_found >= level_req:
            base += pts_level
            # append a representative word
            for w in SENIORITY_LEVELS[level_found]:
                if re.search(rf"\b{re.escape(w)}\b", text):
                    matched.append(w)
                    break

    # Normalize to percent
    percent = round((base / max_points) * 100)
    # Source tweak
    percent += SOURCE_BONUS_PERCENT.get(source, 0)
    percent = max(0, min(100, percent))
    return percent, sorted(set(matched))

# ================== Routes ==================
@app.route("/api/health", methods=["GET"])
def health():
    return {"status": "ok", "serpapi_key_loaded": bool(SERP_KEY), "gl": SERP_GL, "hl": SERP_HL}

@app.route("/api/usage", methods=["GET"])
def usage():
    try:
        return get_serpapi_usage_now(), 200
    except requests.HTTPError as e:
        return {"error": f"SerpAPI account call failed: {e}"}, 502
    except Exception as e:
        return {"error": str(e)}, 500

@app.route("/api/search", methods=["POST"])
def search():
    if not SERP_KEY:
        return jsonify({"error": "Missing SERPAPI_API_KEY"}), 400

    # Live quota guard
    try:
        info = get_serpapi_usage_now()
    except Exception as e:
        return jsonify({"error": f"Could not verify SerpAPI usage: {e}"}), 502
    if info["remaining"] <= 0:
        return jsonify({"error": "API quota exceeded (monthly)", "usage": info}), 429
    if info["hourly_limit"] and info["hourly_used"] >= info["hourly_limit"]:
        return jsonify({"error": "Hourly throughput limit reached", "usage": info}), 429

    data = request.get_json(force=True) or {}
    job_title = str(data.get("job_title", "")).strip()
    skills_raw = data.get("skills", [])
    skills = [s.strip() for s in (skills_raw.split(",") if isinstance(skills_raw, str) else skills_raw) if s and s.strip()]
    location = str(data.get("location", "")).strip()
    experience = str(data.get("experience", "")).strip()
    num = int(data.get("num_results", DEFAULT_NUM_RESULTS))
    num = max(5, min(num, MAX_RESULTS_HARD))
    sources = data.get("sources") or ["linkedin", "pdf", "github"]

    # Build queries (LI:2, PDF:2, GH:2) — we will round-robin up to MAX_CALLS_PER_SEARCH
    per_source_queries = {}
    for src in sources:
        builder = QUERY_BUILDERS.get(src)
        if not builder:
            continue
        qs = builder(job_title, skills, location)
        per_source_queries[src] = qs[:2]

    api_calls = 0
    raw_hits, seen_links = [], set()
    rounds = max((len(qs) for qs in per_source_queries.values()), default=0)

    for round_idx in range(rounds):
        for src in sources:
            if api_calls >= MAX_CALLS_PER_SEARCH:
                break
            qs = per_source_queries.get(src) or []
            if round_idx >= len(qs):
                continue

            qv = qs[round_idx]
            try:
                page = fetch_page(qv, SERP_GL, SERP_HL, start=0, api_key=SERP_KEY)
            except Exception:
                page = []
            api_calls += 1

            for r in page:
                link = r.get("link") or ""
                title = r.get("title", "") or ""
                snippet = r.get("snippet", "") or ""
                if not link or link in seen_links:
                    continue
                lcl = link.lower()

                ok = True
                if src == "linkedin":
                    ok = PROFILE_LI_RE.match(link) and not any(x in lcl for x in EXCLUDE_LI)
                elif src == "pdf":
                    # --- 0) Drop anonymized / generated CVs (job boards that mask names) ---
                    stext = f"{title} {snippet}".lower()
                    # phrases like: "CV référence 859624 généré par ..." or masked fields "*****"
                    if ("référence" in stext or "généré par" in stext or "generated by" in stext
                        or re.search(r"\*{2,}", stext)):          # **** ***** etc.
                        continue

                   
                    # --- 1) Keep only resume-like links (true PDFs or CV hints on Drive/Dropbox/OneDrive) ---
                    if not is_pdf_like(link, title):
                        ok = False
                    else:
                        # --- 2) Tighten relevance: must mention job title OR at least one skill ---
                        jt_ok = (job_title.strip().lower() in stext) if job_title else False
                        skill_ok = any((s or "").strip().lower() in stext for s in skills)
                        ok = jt_ok or skill_ok
                elif src == "github":
                    ok = (GITHUB_USER_RE.match(link) or GITHUB_REPO_RE.match(link)) and not any(x in lcl for x in EXCLUDE_GH)
                if not ok:
                    continue

                seen_links.add(link)
                raw_hits.append({"source": src, "link": link, "title": title, "snippet": snippet})

        if api_calls >= MAX_CALLS_PER_SEARCH:
            break

    # Soft gate for LI/GH (job_title OR ≥1 skill); PDF already gated above
    def passes_gate(item):
        if item["source"] == "pdf":
            return True
        text = f"{item['title']} {item['snippet']}".lower()
        jt = (job_title or "").strip().lower()
        jt_ok = (jt and jt in text)
        skills_ok = any((s or "").strip().lower() in text for s in skills)
        if item["source"] == "github":
            return skills_ok or jt_ok
        return jt_ok or skills_ok

    filtered = [it for it in raw_hits if passes_gate(it)]

    # Score → percent, with source tweaks
    scored = []
    for it in filtered:
        pct, matched = compute_percent_score(it["title"], it["snippet"], job_title, skills, location, experience, it["source"])
        # Extra tiny penalty for obvious PDF templates
        if it["source"] == "pdf" and any(h in it["link"].lower() for h in PDF_TEMPLATE_HINTS):
            pct = max(0, pct - 3)
        it["score"] = pct
        it["matched_keywords"] = matched
        scored.append(it)

    # Sort by % desc, prefer LinkedIn on ties
    scored.sort(key=lambda x: (-x["score"], 0 if x["source"] == "linkedin" else (1 if x["source"] == "github" else 2), x.get("title","")))

    # Enforce PDF share cap in the final list
    pdf_cap = max(1, int(num * PDF_MAX_SHARE))
    out, counts = [], {"pdf": 0, "github": 0, "linkedin": 0}
    for it in scored:
        if len(out) >= num:
            break
        if it["source"] == "pdf" and counts["pdf"] >= pdf_cap:
            continue
        out.append(it)
        counts[it["source"]] = counts.get(it["source"], 0) + 1

    return jsonify({
        "count": len(out),
        "results": out,
        "usage": info,            # live usage
        "gl": SERP_GL, "hl": SERP_HL,
        "sources": sources,
        "api_calls": api_calls,
        "limits": {"pdf_max_share": PDF_MAX_SHARE, "pdf_cap": pdf_cap}
    })

# ================== Serve SPA (if built) ==================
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

# ================== Entrypoint ==================
if __name__ == "__main__":
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5001"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    print(f"Starting Flask on {host}:{port}")
    print(f"SERPAPI_GL={SERP_GL} SERPAPI_HL={SERP_HL}")
    print("Serving SPA from:", DIST_DIR if _dist_exists() else "(not found, API only)")
    app.run(host=host, port=port, debug=debug)
