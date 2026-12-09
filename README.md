# DocuMind — AI Legal Document Analysis & Contract Assistant

> **Enterprise Legal-Document Intelligence Platform**  
> Analyze contracts, extract critical clauses and obligations, flag legal risks, compare document revisions, and query your portfolio with grounded, page-cited answers powered by **LangChain**, **LangGraph**, and **FastAPI**.

---

## Architecture Overview

```
┌────────────────────────────────────────────────────────┐
│               React 19 + TypeScript Dashboard          │
│       Vite • Tailwind CSS • Compare • Chat • Reports   │
└───────────────────────────┬────────────────────────────┘
                            │ REST API (/api or VITE_API_URL)
┌───────────────────────────▼────────────────────────────┐
│            FastAPI Python Backend (Port 8000)          │
│  ┌───────────────────────┐  ┌────────────────────────┐ │
│  │ LangGraph Legal Agent │  │ Multi-Format Parsers   │ │
│  │ • Intent & HyDE Expand│  │ • PyMuPDF (PDF)        │ │
│  │ • Hybrid Dense + BM25 │  │ • python-docx (DOCX)   │ │
│  │ • Clause & Risk Audit │  │ • pandas/openpyxl      │ │
│  │ • Grounded Synthesis  │  │ • SimHash Dedup & OCR  │ │
│  └───────────────────────┘  └────────────────────────┘ │
└──────────────┬───────────────────────────┬─────────────┘
               │                           │
┌──────────────▼───────────┐ ┌─────────────▼─────────────┐
│ SQLAlchemy + PostgreSQL  │ │  Redis Cache & Task State │
│ (pgvector / SQLite Dev)  │ │  (In-Memory Fallback)     │
└──────────────────────────┘ └───────────────────────────┘
```

---

## Core Capabilities

1. **Agentic Legal RAG (`LangGraph` + `LangChain`)**:
   - Four-stage `StateGraph` workflow: **Classify Intent & HyDE Expand → Hybrid Dense + BM25 + RRF Retrieval → Clause & Risk Signal Detection → Grounded Citation Synthesis**.
   - Supports **OpenAI** (`gpt-4o-mini` + `text-embedding-3-small`), **Google Gemini**, or **Groq**, with an offline extractive fallback when no API key is configured.
2. **Contract Clause & Risk Extraction (`Pydantic v2`)**:
   - Extracts signatories, organizations, dates, deadlines, monetary caps, payment terms, critical clauses, and risk levels (`high` / `medium` / `low`).
3. **Word-Level Redline Comparison Engine**:
   - Sequence-aligned clause diffing and word-level token alignment (`difflib.SequenceMatcher` + `WordLevelDiffEngine`) with dynamic executive summaries and risk flags for any two documents.
4. **Multi-Format Document Ingestion**:
   - Parses PDF (`PyMuPDF`), Word (`python-docx`), Excel/CSV (`pandas`, `openpyxl`), and TXT into page-preserving chunks with SimHash deduplication, OCR normalization, and PII detection.
5. **Audit Trails & ReportLab PDF Exports**:
   - SHA-256 hash-chained activity logs (`/api/reports/verify-audit-chain`) and downloadable PDF executive audit reports (`/api/reports/pdf`).

---

## Tech Stack

- **Language & Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2.x
- **AI & Agentic Framework**: LangChain (`langchain-core`, `langchain-openai`, `langchain-google-genai`, `langchain-groq`), LangGraph (`StateGraph`)
- **Database & Vector Storage**: PostgreSQL (`pgvector` in production) / SQLite (local dev)
- **Cache & Task State**: Redis (with automatic in-memory fallback)
- **Frontend Dashboard**: React 19, TypeScript, Vite, Tailwind CSS v4, React Router v7
- **API Testing**: Postman Collection ([DocuMind.postman_collection.json](file:///d:/Project/DocuMind/docs/DocuMind.postman_collection.json)) & Pytest

---

## Local Setup & Running

### 1. Environment Configuration
```bash
cp .env.example .env
```
Add your server-side API key (`OPENAI_API_KEY`, `GEMINI_API_KEY`, or `GROQ_API_KEY`) to `.env`. Never commit `.env`.

### 2. Install & Run Backend (FastAPI on port `8000`)
```bash
pip install -r backend/requirements.txt
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --reload
```
Swagger UI: `http://localhost:8000/docs`

### 3. Install & Run Frontend (React + Vite on port `5173`)
```bash
cd client
npm install
npm run dev
```
Or run both from the repository root:
```bash
npm run dev
```

### Demo Credentials
- **Email**: `alex.morgan@documind.io`
- **Password**: `demo12345`

---

## Testing & Postman

### Automated Pytest Suite
```bash
python -m pytest backend/tests -v
```

### Frontend Type-Check & Build
```bash
cd client && npm run build
```

### Postman API Testing
Import [docs/DocuMind.postman_collection.json](file:///d:/Project/DocuMind/docs/DocuMind.postman_collection.json) into Postman, run **Authentication → Login**, and test every endpoint with automatically populated `{{token}}`.

---

## PaaS Deployment (Render + Vercel) & Docker

- **Render Blueprint (Backend + PostgreSQL + Redis)**: Use [render.yaml](file:///d:/Project/DocuMind/render.yaml) (or [Procfile](file:///d:/Project/DocuMind/Procfile)). Set `OPENAI_API_KEY` in Render environment variables.
- **Vercel (Frontend)**: Deploy the `client/` directory using [client/vercel.json](file:///d:/Project/DocuMind/client/vercel.json) and set `VITE_API_URL=https://<your-backend-url>/api`.
- **Docker Compose**:
  ```bash
  docker-compose up --build -d
  ```

---

## Key Documentation

- [Production Deployment Runbook](file:///d:/Project/DocuMind/docs/DEPLOYMENT_RUNBOOK.md)
- [Security Audit & Compliance Matrix](file:///d:/Project/DocuMind/docs/SECURITY_AUDIT.md)
- [Engineering Plan](file:///d:/Project/DocuMind/DEVELOPMENT_PLAN.md)
