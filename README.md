# HR-Recruit

A lightweight, multi-source recruiter finder: enter a target **role, skills, experience, and location**, and the app surfaces **real people** matching your criteria.  
Stack: **Python backend** + **Vue frontend**. Docker support.

> ⚠️ This project relies on third-party search providers (e.g., SerpAPI). Be mindful of rate limits and each site’s Terms of Service.

---

## ✨ Features

- **Unified search API**: query multiple sources with one request (e.g., LinkedIn via SerpAPI).
- **Location-aware** matching (e.g., _“Rabat, Morocco”_).
- **Source transparency** in the UI (each result shows where it came from).
- **PDF result support** (when the source provides PDFs; useful for CVs/resumes, profiles exported as PDF).
- Basic **scoring & deduplication** (keep the best match per person/link).
- Export **JSON/CSV** (frontend button or API param).

---

## 🗂️ Project Structure

```
Hr-recruit/
├── Backend/
│   └── server/           # Python backend (Flask/FastAPI style app.py)
├── Frontend/
│   └── client/           # Vue client (Vite)
├── .dockerignore
├── .gitignore
├── Dockerfile
└── README.md             # (this file)
```

> Note: Adjust the tree above if your folders differ.

---

## 🧰 Prerequisites

- **Python** 3.10+
- **Node.js** 18+ and **npm** or **pnpm/yarn**
- A **SerpAPI API key** (for search). Create one at serpapi.com and copy your key.

---

## 🔐 Environment Variables

Create `Backend/server/.env` with at least:

```
# Required
SERPAPI_API_KEY=your_serpapi_key

# Optional
PORT=8000
HOST=0.0.0.0
CORS_ORIGINS=http://localhost:5173
RESULTS_PER_SOURCE=10
ENABLE_PDF_SOURCES=true
```

---

## 🚀 Run Locally

### 1) Backend

```bash
cd Backend/server
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
# If it's Flask:
python app.py
# If it's FastAPI/Uvicorn:
# uvicorn app:app --host 0.0.0.0 --port 8000 --reload
```

The API should be available at: `http://localhost:8000`

### 2) Frontend

```bash
cd Frontend/client
npm install
npm run dev
```

The web app should be available at: `http://localhost:5173`

---

## 📡 API (Quick Reference)

> Exact routes may differ slightly depending on your `app.py`. Below is the intended contract.

### `POST /api/search`

Search for people based on role/skills/location.

**Request body (JSON):**

```json
{
  "job_title": "AI-Native Software Engineer",
  "required_skills": ["React", "Python", "LLM"],
  "experience_years": 2,
  "location": "Paris, France",
  "sources": ["linkedin", "google"],
  "max_results": 25,
  "include_pdfs": true
}
```

**Response (JSON):**

```json
{
  "query": {
    "job_title": "AI-Native Software Engineer",
    "location": "Paris, France"
  },
  "results": [
    {
      "name": "Jane Doe",
      "title": "Software Engineer - AI",
      "location": "Paris Area, France",
      "skills": ["React", "Python", "Serverless"],
      "source": "linkedin",
      "url": "https://www.linkedin.com/in/...",
      "score": 0.87,
      "snippet": "Built LLM-powered internal tools...",
      "is_pdf": false
    }
  ],
  "meta": { "total": 42, "deduplicated": 33, "took_ms": 1480 }
}
```

### `GET /api/health`

Simple health check.

---

## 🐳 Run with Docker

From the repo root:

```bash
docker build -t hr-recruit .
docker run --rm -p 8000:8000   --env-file Backend/server/.env   hr-recruit
```

> The provided `Dockerfile` may serve the backend only. If you’d like one container to build the Vue client and serve it behind the API, consider a multi-stage Dockerfile or a docker-compose setup with Nginx.

---

## 🧪 Testing (optional)

If you add tests:

```bash
cd Backend/server
pytest -q
```

---

## 🛡️ Security, Ethics & Compliance

- Respect each site’s **Terms of Service** and **robots.txt**.
- Avoid excessive requests; use **rate limiting** and **caching**.
- Process **personal data** responsibly: obtain consent if required and comply with local laws (e.g., GDPR).
- Provide **source attribution** in the UI (already supported).

---

## 🗺️ Roadmap

- [ ] Better ranking/scoring per candidate (hybrid keyword + semantic).
- [ ] Configurable **multi-query per source** for recall.
- [ ] Enhanced **PDF parsing** (title, contacts).
- [ ] CSV export from the UI.
- [ ] Source-specific toggles in the frontend.
- [ ] Add CI + linting hooks.

---

## 🤝 Contributing

1. Fork the repo and create a feature branch.
2. Keep changes small and focused.
3. Open a PR with a clear description and screenshots (for UI changes).

---

## 📄 License

No license has been declared yet. If you intend this to be open-source, add a `LICENSE` file (MIT is a common choice).

---

## 🙏 Acknowledgements

- SerpAPI for search endpoints.
