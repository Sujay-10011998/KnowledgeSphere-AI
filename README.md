# KnowledgeSphere AI

**Enterprise AI knowledge management and retrieval-augmented generation (RAG) platform.**

KnowledgeSphere AI turns an organization's documents into a searchable, conversational knowledge base. Teams upload files in almost any office format, and the platform extracts, cleans, chunks and indexes them. People can then search, chat, summarize and compare documents, and every answer cites its sources down to the page and passage.

---

## Table of contents

1. [Highlights](#1-highlights)
2. [System architecture](#2-system-architecture)
3. [Technology stack](#3-technology-stack)
4. [Project structure](#4-project-structure)
5. [Core workflows](#5-core-workflows)
6. [Backend features](#6-backend-features)
7. [AI & RAG engine](#7-ai--rag-engine)
8. [Document processing](#8-document-processing)
9. [Database](#9-database)
10. [Frontend features](#10-frontend-features)
11. [Security](#11-security)
12. [Observability & operations](#12-observability--operations)
13. [API reference](#13-api-reference)
14. [Configuration](#14-configuration)
15. [Getting started](#15-getting-started)
16. [Testing & quality](#16-testing--quality)
17. [RAG evaluation](#17-rag-evaluation)
18. [Roadmap](#18-roadmap)

---

## 1. Highlights

| Area | What you get |
|---|---|
| **Grounded answers** | Every chat answer comes with numbered citations, a confidence level and the limits of the evidence behind it. |
| **Hybrid retrieval** | Retrieval combines dense vector search (ChromaDB) with BM25-style keyword scoring, then reranks with a cross-encoder. |
| **Streaming chat** | Answers stream token by token over Server-Sent Events. Follow-up questions are rewritten so they stand alone. |
| **Many formats** | Supported formats: PDF (including scanned PDFs, via OCR), DOCX, DOC, PPTX, XLSX, CSV, TXT, MD, HTML, JSON, XML, and images (PNG, JPG, WEBP, TIFF, BMP). |
| **Multi-provider LLMs** | Groq by default (`openai/gpt-oss-120b`, free tier), or any OpenAI-compatible server, Anthropic Claude, or local Ollama models. |
| **Multi-tenant** | Organizations, workspaces, knowledge bases, ADMIN/MANAGER/USER roles and email invitations. |
| **Enterprise auth** | JWT access and refresh tokens; Google, Microsoft and GitHub OAuth; password reset; rate limiting; account lockout. |
| **Admin insight** | Usage and cost dashboards per model, operation, day and user; answer feedback reports; audit logs. |
| **Production hygiene** | Alembic migrations, structured JSON logs, request IDs, health and readiness probes, more than 130 automated tests. |

---

## 2. System architecture

### 2.1 High-level view

```mermaid
flowchart LR
    subgraph Client["Browser"]
        UI["Next.js 15 frontend<br/>React 19 · TanStack Query · zustand"]
    end

    subgraph API["FastAPI backend (/api/v1)"]
        MW["Middleware<br/>CORS · request ID · rate limit · logging"]
        EP["Endpoints<br/>auth · documents · chat · search · admin …"]
        SVC["Services<br/>authorization · org · notifications · usage · email"]
        RAG["RAG engine<br/>retrieve → rerank → prompt → generate"]
        DP["Document pipeline<br/>detect → extract → OCR → normalize → chunk → embed"]
        Q["Job queue<br/>thread pool or Celery"]
    end

    subgraph Data["Data layer"]
        PG[("PostgreSQL (Neon)<br/>or SQLite")]
        VS[("ChromaDB<br/>vector store")]
        FS[("File storage<br/>uploads / versions")]
        RD[("Redis<br/>optional, for Celery")]
    end

    subgraph AI["Model providers"]
        LLM["LLMs: Groq · Anthropic · Ollama"]
        EMB["Embeddings: sentence-transformers · Ollama"]
        RR["Cross-encoder reranker"]
    end

    UI -- "REST + SSE (JWT)" --> MW --> EP --> SVC
    EP --> RAG
    EP --> Q --> DP
    Q -.-> RD
    DP --> FS
    DP --> PG
    DP --> EMB
    DP --> VS
    RAG --> VS
    RAG --> PG
    RAG --> RR
    RAG --> LLM
    SVC --> PG
```

### 2.2 Architectural principles

- **Layered backend.** Each layer has one job:
  - Endpoints validate input and enforce permissions.
  - Services hold the business rules.
  - The `ai/` and `document_processing/` packages hold the domain engines.
  - Models map the tables.
- **SQL is the source of truth.** Chunk text and embeddings are stored in SQL. ChromaDB is an index that can be rebuilt: if it is missing or out of date, retrieval re-indexes documents the first time they are used.
- **Pluggable providers.** The LLM, the embedding model, the vector store mode (embedded or HTTP), the task queue (thread pool or Celery) and the email transport (console or SMTP) are each chosen by environment variable.
- **Authorization before retrieval.** Every search, chat, summary or comparison first narrows the candidate chunks to documents the caller may read: their organization, workspace or knowledge base. Only then does any scoring run.
- **Degrade, don't fail.** Some components can fail without stopping the request:
  - If embeddings fail, retrieval falls back to keyword search.
  - If the reranker is unavailable, retrieval keeps the hybrid order.
  - If writing to the vector store fails, ingestion still completes.
- **Stateless API.** Authentication uses JWTs, and nothing about a user is kept in server memory. Background work is handed to a queue.

### 2.3 Request lifecycle

1. The request arrives. The middleware assigns or propagates an `X-Request-ID` and starts a timer.
2. CORS checks the origin against `CORS_ORIGINS`.
3. Rate-limited routes (sign-in, registration, password reset) check a sliding-window counter.
4. The endpoint resolves the current user from the bearer token and checks their role and scope.
5. The service and engine code runs. Database sessions are scoped to the request.
6. A structured JSON log line records the method, path, status, duration and request ID.

---

## 3. Technology stack

### Backend

| Concern | Technology |
|---|---|
| Web framework | FastAPI 0.115+, Uvicorn |
| Validation & settings | Pydantic 2, pydantic-settings (reads the root `.env`) |
| ORM & migrations | SQLAlchemy 2.0, Alembic |
| Database | PostgreSQL (Neon serverless) in production; SQLite for local development and tests |
| Vector store | ChromaDB, either embedded (persistent directory) or as an HTTP server |
| Embeddings | sentence-transformers (local `BAAI/bge-large-en-v1.5`, default) or Ollama |
| Reranking | sentence-transformers cross-encoder (`ms-marco-MiniLM-L-6-v2`) |
| LLMs | Groq via its OpenAI-compatible API (plain HTTP), Anthropic, Ollama |
| Document parsing | PyMuPDF, python-docx, python-pptx, openpyxl, `html.parser`, defusedxml, LibreOffice (optional, for `.doc`) |
| OCR | RapidOCR (ONNX Runtime), with Tesseract as an alternative |
| Image understanding | A vision model (`OPENAI_MODEL_FOR_IMAGE`, Groq `qwen/qwen3.8-27b` by default) describes each uploaded image |
| Background jobs | In-process thread pool (default) or Celery with Redis |
| Auth | JWT (PyJWT), bcrypt password hashing (passlib), OAuth 2.0 |

### Frontend

| Concern | Technology |
|---|---|
| Framework | Next.js 15.5 (App Router, Turbopack), React 19, TypeScript 5 |
| Server state | TanStack Query v5 |
| Client state | zustand 5 |
| HTTP | axios (REST) and `fetch` streams (SSE) |
| Styling | Tailwind CSS 3, light and dark themes |
| Charts | Recharts 3 |
| Markdown | react-markdown |
| Quality | ESLint 9 (flat config), Vitest 3, Playwright |

---

## 4. Project structure

```text
KnowledgeSphere_AI/
├── backend/                     FastAPI application
├── frontend/                    Next.js application
├── docs/                        Detailed documentation (in progress)
├── scripts/                     create_admin.py (first administrator) · init_db.py (planned)
├── storage/uploads/             Uploaded files (local storage mode)
├── chroma_data/                 Embedded ChromaDB persistence
├── .env.example                 Template for every configuration key
└── README.md
```

### 4.1 Backend

```text
backend/
├── fastapi_server.py            Entry point: mounts /static and runs Uvicorn (default 127.0.0.1:8002)
├── alembic.ini
├── requirements.txt
├── migrations/versions/
│   ├── 0001_baseline_schema.py
│   └── 0002_accounts_notifications_usage_feedback.py
├── evaluation/
│   ├── run_eval.py              Retrieval/answer quality harness
│   └── eval_set.example.json
├── tests/                       pytest suite (SQLite, no external services)
└── app/
    ├── main.py                  App factory: middleware, routers, health, startup migrations
    ├── core/                    config · database · security · logging · request_context
    │                            rate_limit · migrations · dependencies
    ├── api/v1/endpoints/        auth · users · organizations · workspaces · knowledge_bases
    │                            documents · upload · search · chat · summaries · comparisons
    │                            notifications · admin
    ├── models/                  SQLAlchemy models (see §9)
    ├── schemas/                 Pydantic request/response models
    ├── services/                authorization · knowledge_scope · organization · role · notification
    │                            email · usage · document_storage
    ├── ai/
    │   ├── llm_provider.py      Provider factory, retries, timeouts
    │   ├── providers/           anthropic_provider.py
    │   ├── embeddings/          embedding_provider.py · embedding_service.py
    │   ├── retrieval/           relevance.py (hybrid) · reranker.py · vector_search.py
    │   ├── vector_store/        chroma_client.py · index_manager.py
    │   └── rag/                 rag_service.py · prompt_templates.py · citation_service.py
    ├── document_processing/
    │   ├── ingestion/           file_detector · file_validator · file_registry · ingestion_service
    │   ├── extractors/          pdf · docx · doc · powerpoint · excel · csv · txt
    │   │                        html · json · xml · image (+ base)
    │   ├── ocr/                 ocr_service.py
    │   ├── normalization/       text_normalizer.py
    │   ├── chunking/            text_chunker.py · chunking_service.py
    │   └── pipeline/            processing_pipeline.py
    └── workers/                 document_queue.py · celery_app.py
```

### 4.2 Frontend

```text
frontend/
├── next.config.ts               distDir .next-dev in development, .next for builds
├── eslint.config.mjs · vitest.config.mts · playwright.config.ts
├── e2e/                         Playwright specs + mocked-API fixtures
└── src/
    ├── app/
    │   ├── (auth)/              login · register · forgot-password · reset-password
    │   │                        invite/[token] · oauth/callback
    │   ├── (dashboard)/         dashboard · documents · documents/[id] · upload · search
    │   │                        chat · compare · knowledge-bases · workspaces · workspaces/[id]
    │   │                        analytics · activity · admin · users · settings · profile
    │   ├── error.tsx · global-error.tsx · not-found.tsx
    │   └── page.tsx             Splash / redirect
    ├── components/
    │   ├── layout/              app-shell · backend-status banner · notification-bell
    │   ├── rag/                 rag-answer (citations, confidence, sources)
    │   ├── documents/           document-viewer (page images + highlight overlays)
    │   ├── admin/               usage-dashboard · feedback report
    │   ├── organization/        overview · invitations · members panels
    │   ├── auth/                password-rules
    │   └── ui/                  toaster · error-fallback · pagination · primitives
    ├── lib/                     api · sse · rag · search · format · file-types
    │                            navigation · password · utils (+ __tests__)
    ├── providers/               app-providers (QueryClient, toasts, theme)
    └── stores/                  auth (zustand)
```

---

## 5. Core workflows

### 5.1 Document upload & ingestion

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant FE as Frontend
    participant API as Upload API
    participant Q as Job queue
    participant P as Pipeline
    participant DB as SQL DB
    participant V as ChromaDB

    U->>FE: Drop files
    FE->>FE: Check extension & size
    FE->>API: POST /documents/upload
    API->>API: Validate type, size, signature; file checksum
    alt Identical file already exists
        API-->>FE: 409 {code: "duplicate", existing_document_id}
        FE-->>U: "Open existing" or "Upload anyway"
    else New file
        API->>DB: Document + version + job (status=queued)
        API->>Q: Enqueue job
        API-->>FE: 201 {id, status: queued}
        Q->>P: Run job
        P->>P: Extract text (OCR if scanned) → normalize → chunk
        P->>DB: Save text + all chunks in one batch (status=indexing)
        Note over P,DB: Searchable by keyword now (well under a second)
        P->>P: Embed chunks
        P->>DB: Store embeddings
        P->>V: Upsert vectors (non-fatal on failure)
        P->>DB: status=completed
        P-->>U: Notification "document is ready"
        FE->>API: Poll GET /documents/{id}/status
    end
```

Steps in detail:

1. **Detection and validation.** The file type is detected from the extension, the MIME type and the file signature. Size limits are enforced (`MAX_UPLOAD_SIZE_MB`), and unsafe or unsupported files are rejected.
2. **Duplicate detection.** If the checksum matches an existing document, the upload returns HTTP 409. Sending `allow_duplicate=true` overrides this.
3. **Versioning.** `POST /documents/{id}/versions` stores a new version of an existing document and reprocesses it. Earlier versions remain downloadable.
4. **Extraction.** A format-specific extractor runs. Page markers (`[Page N]`) and sheet markers (`[Sheet: X]`) are kept so citations can point to the exact location.
5. **OCR.** Pages with less text than `OCR_MIN_PAGE_CHARS` are rendered and recognized, up to `OCR_MAX_PAGES`.
6. **Normalization and chunking.** Whitespace and unicode are cleaned. The text is split into overlapping chunks (`CHUNK_SIZE`, `CHUNK_OVERLAP`), and each chunk gets a stable ID.
7. **Searchable at once, then embedded.** The text and all chunks are written in one batched insert, and the status becomes `indexing`. From then on, the document can be found and cited through keyword search. The chunks are then embedded in the background. Vectors are saved in batched updates and upserted into ChromaDB, and the document becomes `completed`, with full hybrid search.
8. **Completion.** The status becomes `completed` or `failed`, and the uploader gets an in-app and/or email notification.

### 5.2 RAG chat (streaming)

```mermaid
sequenceDiagram
    autonumber
    participant FE as Chat UI
    participant API as POST /chat/stream
    participant R as RAG service
    participant DB as SQL DB
    participant V as Vector store
    participant L as LLM

    FE->>API: question, session_id, scope
    API->>R: prepare()
    R->>R: Detect intent (question / summary / comparison)
    R->>R: Condense follow-up into a standalone query
    R->>DB: Load authorized chunks (scope filter)
    R->>V: Dense search
    R->>R: Keyword/BM25 scores, fuse, threshold
    R->>R: Cross-encoder rerank
    API-->>FE: event: meta (session, sources, retrieval info)
    R->>L: Grounded prompt with numbered sources
    loop Each token
        L-->>R: token
        API-->>FE: event: token
    end
    R->>R: finalize(): citations, confidence, limitations
    R->>DB: Save messages + LLM usage (tokens, cost, latency)
    API-->>FE: event: done (answer, citations, confidence)
```

- If nothing in the scope is relevant enough, the assistant says so instead of guessing.
- Errors that happen mid-stream arrive as an `error` event. The UI keeps the partial answer and shows a retry option.
- Users can rate an answer (helpful or not, with an optional comment). Ratings feed the admin feedback report.

### 5.3 Semantic search

1. `GET /search/facets` lists the file types and categories available to the user, with counts.
2. `POST /search/` takes the query and optional filters: `file_types`, `categories`, `document_ids`, `uploaded_after`, `uploaded_before` and `limit`.
3. It runs the same hybrid retrieval and reranking as chat, without calling an LLM.
4. Each result includes a relevance level, matched terms, an excerpt, and a page or chunk reference. The UI groups results by document and links each one to the viewer at the right passage.

### 5.4 Summaries & comparison

- **Summaries:** `POST /summaries/documents/{id}` produces a `brief`, `detailed` or `executive` summary. Summaries are cached, and `GET` returns the latest one.
- **Comparison:** compares 2–5 documents, or one document with a file from the user's computer that is never added to documents. Each comparison combines an exact analysis (no AI) with an AI explanation, as described below.

#### Exact analysis (`backend/app/services/comparison/`)

| Part | What it does |
|---|---|
| **Text diff** (`diff.py`) | Splits each text into paragraphs (lines a PDF wrapped mid-sentence are joined back) and diffs them over the whole document. Changed paragraphs also get a word-level diff. Long unchanged runs fold into "N unchanged paragraphs". |
| **Sections** (`sections.py`) | Finds headings (numbered, `§`, `Section 4`, ALL CAPS, short title lines; pages when there are none). Pairs sections by heading and word-frequency similarity, so a moved, renumbered or renamed section still lines up. Each section is reported as same, changed, moved, or only in one document. |
| **Key values** (`facts.py`) | Extracts dates, amounts, percentages, durations, emails and links. Lines them up across documents by the words that label them ("notice period"), not by their value, so "30 days → 60 days" shows as one change. Equivalent forms count as equal ("thirty days" = "30 days", "USD 1,000.00" = "$1000", "1 March 2025" = "2025-03-01"). |
| **Scores** (`similarity.py`) | *Text match*: the share of identical text, from the diff. *Meaning similarity*: the average best-match cosine between the documents' stored chunk embeddings (no new embedding calls), calibrated so unrelated text scores near 0. *Shared vocabulary*: the overlap of distinctive terms. |

#### Comparison types

- **Versions:** chosen automatically when the text match is at least 35%, or by the user.
  - The diff leads.
  - The AI receives a digest of the exact changes, under "Detected differences", and is told to explain only those changes.
- **Different documents:**
  - The AI compares the topics.
  - The digest lists only the values that differ.
  - With 3–5 documents, the result adds pairwise scores and one values table with a column per document.
- **Same files are refused:**
  - The same document twice, two documents with the same checksum, or identical extracted text gets `422 {"code": "same_documents", "detail": "Both files are the same. Choose different files to compare."}`.
  - The UI shows this message in a popup for 3 seconds.

#### Saving, sharing and export

- **Saved for the owner:** every comparison is saved in the `comparisons` table.
- **Sharing:** the owner can share a comparison with their organization.
  - A colleague can open a shared comparison only if they can read every compared document.
  - Anyone else gets 404.
- **Export:** PDF, Word or Markdown.
- **Streaming:** the analysis arrives at once, then the AI text streams as it's written.

### 5.5 Authentication & account security

```mermaid
flowchart TD
    A[Sign in] --> B{Rate limit OK?}
    B -- no --> R429[429 Too Many Requests]
    B -- yes --> C{Account locked?}
    C -- yes --> R423[423 Locked · minutes remaining]
    C -- no --> D{Password valid?}
    D -- no --> E[Count failed attempt] --> F{≥ LOGIN_MAX_FAILED_ATTEMPTS?}
    F -- yes --> G[Lock for LOGIN_LOCKOUT_MINUTES]
    F -- no --> R401[401]
    D -- yes --> H[Reset counter · issue access + refresh tokens]
    H --> I[Refresh tokens rotate on /auth/refresh]
```

- **Password reset:**
  1. `forgot-password` sends a single-use link that expires after `PASSWORD_RESET_TOKEN_MINUTES`.
  2. `reset-password/verify` checks the link.
  3. `reset-password` sets the new password and revokes existing refresh tokens.
- **OAuth (Google, Microsoft, GitHub):**
  1. `start` redirects the browser to the provider.
  2. `callback` links or creates the account.
  3. The frontend receives a short-lived one-time code and swaps it for tokens at `exchange`, so tokens never appear in the URL.

### 5.6 Organization invitations

1. An admin or manager invites an email address with a role.
2. The invitee receives a tokenized link: `/invite/{token}`.
3. The invite page shows a public preview: the organization, who invited them, the role and the expiry.
4. A new person registers with the email pre-filled, and the invitation is accepted automatically. A person with an existing account signs in and accepts.
5. Invitations can be resent or revoked, and they expire after `INVITATION_EXPIRE_DAYS`.

### 5.7 Role management (administrators only)

No one becomes an administrator automatically: not the first account registered, and not the person who creates an organization. Every new account is a `USER`.

```mermaid
flowchart LR
    A["First administrator<br/>scripts/create_admin.py"] --> S
    B["Users page<br/>row selector · by-email form"] --> S
    C["REST API<br/>/users/{id}/role · /users/by-email/role<br/>/users/…/make-admin|manager|user"] --> S
    D["PATCH /users/{id} {role}"] --> S
    S["role_service.change_role()<br/>admin check · same organization<br/>keep ≥1 active admin"] --> DB[("users.role<br/>+ audit_logs row")]
    S --> N["In-app + email notification<br/>to the member"]
    DB --> R["Every request re-reads the role from the DB<br/>UI refreshes the member list and the signed-in user's role"]
```

1. **Bootstrap.** A user registers and creates an organization. Whoever runs the server then appoints the first administrator:
   `python scripts/create_admin.py --email you@company.com`. Use `--list` to see accounts, or `--role MANAGER` to set another role.
2. **From then on, administrators change roles.** Any role can be changed to any role, from the UI or the API, by user id or by email.
3. **Guardrails:**
   - Only `ADMIN` may change roles. Managers can still invite people, but only as `USER`.
   - The target must be a member of the administrator's organization.
   - The last active administrator can't be demoted.
   - People outside any organization can't be given a role above `USER`.
4. **Sync.** Every path calls one service, which writes `users.role` and an audit-log row and notifies the member, and the request commits before responding.
   - Authorization reads the role from the database on every request, so a change takes effect immediately, even for sessions that are already signed in.
   - The UI refreshes the member list and the role counts after each change and every 30 seconds.
   - The signed-in user's own role is re-checked when the tab regains focus and every minute, so menus and permissions follow changes made elsewhere (by another admin, the API or the CLI).

### 5.8 Notifications

- **Events:** a document is processed or fails; an invitation is accepted; security events (password changed, account locked); role changes.
- **Channels:** in-app (the bell with an unread count) and email. Users choose channels per event type under **Settings → Notifications**.

### 5.9 File conversion (every signed-in user)

The **Convert** page (`/convert`) converts files between formats. Any signed-in user can use it, whatever their role. Each converted file can be downloaded, or added to the knowledge base exactly like an upload: duplicate check, audit log, processing queue.

| From | To |
|---|---|
| PDF | DOCX, TXT, HTML, PNG, JPG |
| DOCX | PDF, TXT, HTML, RTF |
| DOC | PDF, DOCX, TXT |
| TXT | PDF, DOCX, HTML, MD |
| RTF / ODT | PDF, DOCX, TXT |
| MD | PDF, DOCX, HTML, TXT |
| HTML | PDF, DOCX, TXT |
| XLSX | CSV, PDF, XLS, ODS |
| XLS / ODS | XLSX, CSV, PDF |
| CSV | XLSX, PDF, JSON |
| JSON | XLSX, CSV |
| PPTX | PDF, PPT, PNG, JPG |
| PPT | PPTX, PDF |
| ODP | PDF, PPTX |
| PNG / JPG | each other, WEBP, BMP, TIFF, PDF |
| WEBP / BMP / TIFF / SVG | PNG, JPG, PDF |

```mermaid
flowchart LR
    F[File] --> V{Valid type<br/>and signature?}
    V -- no --> E[415 / 422 with a reason]
    V -- yes --> O{Office suite available<br/>for this route?}
    O -- yes --> L[LibreOffice, or Microsoft Office on Windows<br/>exact layout, child process, timeout]
    O -- no --> B[Built-in converters<br/>HTML / sheets / slides / Pillow / PyMuPDF]
    L -- fails --> B
    L --> R[Result kept 2 h<br/>private to its owner]
    B --> R
    R --> D[Download]
    R --> K[Add to documents]
```

- **Two engines.** Conversions that need an office suite's layout engine (Word, Excel and PowerPoint formats, OpenDocument, legacy DOC/PPT/XLS) use **LibreOffice** when it is installed, or **Microsoft Office** through COM automation on Windows. Everything else, and every fallback, uses the built-in converters:
  - documents: every format is read into sanitized HTML; PDF (PyMuPDF), DOCX, TXT, RTF and HTML are written from it;
  - spreadsheets: read into sheets of typed cell values; CSV, XLSX, XLS, ODS, JSON and PDF are written from them;
  - presentations: slides rebuilt from their titles, text, tables, pictures and notes;
  - images: Pillow, and PyMuPDF for SVG and PDF pages.
- **Honest results.** Each result says which engine made it. When the built-in converter rebuilt a file from its content, a note says what may differ ("Simplified"). Conversions that only an office suite can do (PPT input, PPT output) are shown but disabled when none is installed.
- **Several outputs become one ZIP:** PDF or slides to images (one per page), multi-sheet workbooks to CSV, multi-page TIFFs.
- **Office automation is contained.** One conversion at a time, on a private temporary copy, with macros disabled, no dialogs, a dummy password (so protected files fail instead of prompting) and a 180-second timeout. On a timeout only the Office instance that conversion started is ended; an Office window the user has open is never touched.
- **Limits:** 50 MB per file (`MAX_CONVERSION_SIZE_MB`); three conversions run at once and the rest wait; converted files are deleted after `CONVERSION_RESULT_TTL_MINUTES` (default 120).

### 5.10 Connectors, imports and media

- **Connectors** (`/connectors`, administrators): Google Drive, SharePoint/OneDrive, Confluence, Notion, Slack and websites. Each connector syncs on a schedule or on demand. New items become documents, and changed items become new versions. Credentials are encrypted with `SECRETS_ENCRYPTION_KEY`. The form for each source explains where to get its token.
- **Import from URL** on the Upload page. Private and loopback addresses are refused.
- **Audio and video** are transcribed with Whisper (`TRANSCRIPTION_MODEL`). Citations point to a time in the recording. Files over 25 MB need `ffmpeg` on the server, except WAV files, which are split automatically.
- **AI tags, summary and entities** are added after processing (`AUTO_TAGGING_ENABLED`). **Near-duplicates** are flagged. **Versions** can be compared with the previous version.

### 5.11 Answers

- **Cited sentences:** each source passage marks the sentence the answer relies on, and the document viewer marks it again.
- **Follow-up suggestions** appear under the newest answer.
- **Out-of-date warning:** a stored answer says so when a cited document has a new version or was deleted.
- **Spreadsheet questions** over CSV/XLSX files are calculated exactly. The answer includes a table, a chart, a plain-words explanation of the calculation, and a CSV download.
- **Deep research** (a toggle in chat) splits the question into sub-questions before writing one answer. Questions in non-Latin scripts are searched in English and answered in the question's language.
- **Approved FAQ answers** are served before any search. Repeated questions are answered from a cache until a cited document changes (`ANSWER_CACHE_TTL_SECONDS`).
- **Voice:** dictate a question or have an answer read aloud, in browsers that support it.
- **Drop or paste files** into the chat to upload and attach them.

### 5.12 Working together

- **Shared chats:** shared with colleagues in the same organization; read-only.
- **Comments:** on answers and documents, with `@mentions`.
- **Flag an answer:** flagged answers go to the **Review queue** (`/admin/reviews`).
- **Pin an answer as FAQ:** pinned answers can be managed at `/knowledge-bases/faq`.
- **Saved searches:** with optional alerts when a new document matches.

### 5.13 Writing and extraction

- **Write** (`/write`): drafts documents from your sources with citations. You can edit and regenerate them, and export to Word or PDF.
- **Extract** (`/extract`): pulls fields (contract and invoice presets, or your own) from documents into a table. Each value links to its page and quote, and the table exports to Excel.

### 5.14 Operations

- **Provider fallback:** when the main AI provider is rate limited or down, the providers in `LLM_FALLBACK_PROVIDERS` are tried in order.
- **Jobs** (`/admin/jobs`): the processing queue, failures with retry, and embedding progress.
- **Answer quality** (`/admin/quality`): test questions, evaluation runs, and satisfaction trends.
- **API & Webhooks** (`/settings/developer`): personal API keys (`Authorization: Bearer ks_...`) and signed webhooks (`X-KnowledgeSphere-Signature`).
- **OpenTelemetry tracing:** `OTEL_ENABLED` and `OTEL_EXPORTER_OTLP_ENDPOINT`.
- **Navigation:** a command palette (Ctrl/⌘+K), keyboard shortcuts (`?` lists them), an installable app (PWA) and a guided start on the dashboard.

---

## 6. Backend features

### Platform & API
- Versioned REST API under `/api/v1`, with OpenAPI documentation at `/docs` and `/redoc`.
- Pagination through `limit`/`offset`. The total is returned in an `X-Total-Count` header, which CORS exposes.
- Consistent error bodies (`detail`, plus a machine-readable `code` where useful).
- File downloads use `Content-Disposition` headers, including for older versions of a document.

### Identity & access
- Registration, sign-in, token refresh with rotation, and sign-out (which revokes the refresh token).
- Profile management: name, avatar upload and password change.
- Role-based access control: **ADMIN**, **MANAGER** and **USER**. No one is promoted automatically.
- Role management, for administrators only:
  - change any role to any role, by user id or email;
  - role-specific endpoints (`make-admin`, `make-manager`, `make-user`);
  - every change is audited, and the member is notified;
  - the last administrator is protected from demotion.
- The first administrator is appointed with `scripts/create_admin.py`.
- User management: filter by role, status or text; activate or deactivate accounts; unlock locked accounts.
- OAuth account linking for Google, Microsoft and GitHub.

### Multi-tenancy
- Organizations: create, rename, leave, remove members, list members.
- Invitations: create, list, resend, revoke, public preview, accept.
- Workspaces with members, and knowledge bases that group documents.
- A knowledge-scope service builds the permitted document set for every query.

### Documents
- List documents with search, sort, order, status, workspace and category filters.
- Get document details and processing status; view chunks; render page images; get highlight rectangles for any chunk.
- Edit metadata (`PATCH`); reprocess; delete (removes vectors and files too).
- Version history with per-version download.

### AI features
- Chat sessions:
  - create, rename, search (`q`), delete;
  - mark favorites;
  - export as Markdown or JSON.
- Streaming and non-streaming chat endpoints.
- Per-message feedback (helpful or not, with an optional comment).
- Document summaries in three styles, and multi-document comparison.

### Administration
- **Analytics:** document, user and chat counts, and activity over time.
- **Usage:** calls, tokens, cost and average latency, broken down by model, operation, day and top users.
- **Feedback:** satisfaction rate and recent negative comments.
- **Audit log:** a record of security-relevant and administrative actions.

---

## 7. AI & RAG engine

### 7.1 Retrieval pipeline (`app/ai/retrieval/relevance.py`)

| Stage | Description |
|---|---|
| **Scope** | Only chunks the caller is allowed to read become candidates. |
| **Tokenize** | Text is lower-cased, tokens are lightly stemmed, and stop words are removed. Filenames count as weak evidence. |
| **Keyword scoring** | Each chunk gets a BM25-style score plus *query-term coverage*. |
| **Dense scoring** | The query is embedded and the nearest neighbours are fetched from ChromaDB (`VECTOR_STORE=chroma`) or scored in-process from SQL vectors. |
| **Fusion** | Semantic and keyword evidence are blended, with `RETRIEVAL_CANDIDATES` chunks kept per signal. |
| **Relevance threshold** | Chunks with weak semantic similarity *and* no keyword coverage are dropped, so off-topic questions return "not found". |
| **Rerank** | A cross-encoder rescores the top candidates (`RERANKER_ENABLED`, `RERANKER_MODEL`, `RERANK_TOP_K`). |
| **Result** | The chunks, the retrieval mode (`hybrid`, `keyword` or `semantic`), timing and statistics. |

### 7.2 Answer generation (`app/ai/rag/`)

- **Intent detection:** each request is treated as a question, a summary or a comparison, and gets the matching prompt template.
- **Query condensing:** with `QUERY_REWRITE_ENABLED`, a follow-up such as "what about contractors?" is rewritten into a standalone question using the chat history.
- **Grounded prompts:** sources are numbered `[1]…[n]`. The model must cite them and must say when the sources do not answer the question.
- **Citation service:** cited sources are parsed from the answer and mapped back to document, page and chunk. Cited and uncited sources are marked separately.
- **Confidence:** each answer is rated `high`, `medium` or `low`, based on relevance and coverage, and comes with a list of evidence limitations.
- **Streaming:** the service exposes `prepare()`, `stream()` and `finalize()`, so the SSE endpoint and the blocking endpoint share one code path.

### 7.3 Providers

| Kind | Options | Notes |
|---|---|---|
| LLM | `openai_compatible` (default: Groq), `anthropic`, `ollama` | `OPENAI_BASE_URL` defaults to `https://api.groq.com/openai/v1` and `OPENAI_MODEL` to `openai/gpt-oss-120b`; put your Groq key (`gsk_...`) in `OPENAI_API_KEY`. Any other OpenAI-compatible server works too. Anthropic defaults to `claude-opus-5-5`. All providers share retries with backoff (`LLM_MAX_RETRIES`) and timeouts (`LLM_TIMEOUT_SECONDS`). |
| Embeddings | `sentence-transformers` (default), `ollama` | Each vector records the model that produced it, so changing models is detected and the affected documents are re-embedded. |
| Vector store | ChromaDB `embedded` or `http` | `CHROMA_MODE`, `CHROMA_HOST`, `CHROMA_PORT`, `CHROMA_SSL`. |

### 7.4 Usage & cost tracking

- Every LLM call writes a row to `llm_usage`. Each row records the provider, model, operation, input and output tokens, cost, latency, user and organization.
- The admin dashboard aggregates these rows into totals, daily trends, per-model and per-operation breakdowns, and top users.

---

## 8. Document processing

| Format | Extractor | Notes |
|---|---|---|
| PDF | PyMuPDF | Keeps the text of each page. Scanned pages go through OCR. Page images feed the viewer. |
| DOCX / DOC | python-docx / LibreOffice (`soffice`) when installed, else built-in text recovery | Paragraphs and tables |
| PPTX | python-pptx | One section per slide, including notes |
| XLSX / CSV | openpyxl / csv | Rows are kept with `[Sheet: X]` markers |
| TXT / MD | plain text | Encoding detection |
| HTML / HTM | Python `html.parser` | Scripts and styles are stripped |
| JSON | json | Flattened into readable key paths |
| XML | defusedxml | Safe against XXE and entity-expansion attacks |
| Images | Vision model + RapidOCR / Tesseract | PNG, JPG, JPEG, WEBP, TIFF, BMP. The vision model writes a description of what the picture shows (stored with the OCR text), so photos and diagrams can be searched and summarized. |

**Pipeline guarantees**

- **Fast path to searchable:** text and chunks are committed *before* embedding (status `indexing`), so a document is keyword-searchable within about a second of upload. No transaction stays open during the slow embedding step.
- **Few database round trips:** chunks go in as one bulk `INSERT`, and vectors as batched `UPDATE`s (psycopg2 `executemany_mode=values_plus_batch`). This matters on a remote Postgres, where every statement pays network latency.
- **Two-stage queue:** text extraction and OCR run for up to 3 documents at once, while embedding runs on a single worker, so the model loads only once. A batch upload overlaps extraction with embedding.
- **No double work:** while a document is `indexing`, retrieval matches it by keyword only and does not embed its chunks inline.
- Each chunk gets a stable ID built from the document, version, index and a content hash.
- Reprocessing replaces old chunks and their vectors in one step.
- Every run is tracked in `processing_jobs`, with its status and error message.
- The queue is selected with `TASK_QUEUE`: the in-process thread pool by default, or `celery` with Redis for horizontal scale.

---

## 9. Database

### 9.1 Engines

- **Production:** PostgreSQL, on Neon serverless, set through `DATABASE_URL`.
- **Development and tests:** SQLite. The test suite never touches the real database.

### 9.2 Schema

| Domain | Tables |
|---|---|
| Identity | `users`, `refresh_tokens`, `password_reset_tokens`, `oauth_accounts`, `oauth_login_codes` |
| Tenancy | `organizations`, `invitations`, `workspaces`, `workspace_members`, `knowledge_bases` |
| Content | `documents`, `document_versions`, `document_chunks`, `processing_jobs` |
| Conversation | `chat_sessions`, `chat_messages` (feedback and favorites are stored on these) |
| Platform | `notifications` (with per-user preferences), `llm_usage`, `audit_logs` |

```mermaid
erDiagram
    organizations ||--o{ users : has
    organizations ||--o{ invitations : issues
    organizations ||--o{ workspaces : owns
    workspaces ||--o{ workspace_members : includes
    workspaces ||--o{ knowledge_bases : contains
    users ||--o{ documents : uploads
    documents ||--o{ document_versions : versions
    documents ||--o{ document_chunks : "split into"
    documents ||--o{ processing_jobs : "processed by"
    users ||--o{ chat_sessions : owns
    chat_sessions ||--o{ chat_messages : contains
    users ||--o{ notifications : receives
    users ||--o{ llm_usage : incurs
    users ||--o{ refresh_tokens : holds
    users ||--o{ oauth_accounts : links
    users ||--o{ audit_logs : "acts in"
```

### 9.3 Migrations

- The Alembic revisions are `0001_baseline_schema` and `0002_accounts_notifications_usage_feedback`.
- **Applied automatically at startup** by `run_migrations()`:
  - A new database is upgraded to `head`.
  - A legacy database created before Alembic is detected, stamped at the baseline, and then upgraded.
  - Running migrations again on a database already at `head` changes nothing.
- To run them by hand: `cd backend && alembic upgrade head`.

---

## 10. Frontend features

### Application shell
- Responsive sidebar navigation with light and dark themes.
- A notification bell with an unread badge and a dropdown panel.
- A banner appears whenever the backend's health check fails.
- Global, route-level and dashboard error boundaries, and a custom 404 page.
- Toasts driven by mutation metadata (`successToast` / `errorToast`).
- Print styles: navigation is hidden when a chat or document is printed.

### Authentication pages
- **Sign in:** OAuth buttons, a lockout message (HTTP 423) with a reset link, and a safe `next` redirect.
- **Register:** live password rules; invitation mode with the email pre-filled.
- **Forgot and reset password:** the token is removed from the address bar once it has been read, and expired links get a clear message.
- **Invitation landing page** (`/invite/[token]`).

### Knowledge features
- **Documents:**
  - a paginated table with search, sort and status filters;
  - bulk-friendly actions: reprocess, download, delete.
- **Document viewer** (`/documents/[id]`):
  - page images with highlighted passages, opened directly from a citation (`?page=&chunk=`);
  - the list of chunks and version history.
- **Upload:**
  - drag and drop, multiple files, per-file progress, status polling;
  - a duplicate prompt offering "Open existing" or "Upload anyway".
- **Convert** (`/convert`, every role):
  - drop several files, pick a target format per file (only the conversions this server can do are selectable), convert one or all;
  - each result shows its size, time and engine ("Exact copy" or "Simplified" with an explanation), with **Download** and **Add to documents** (with the duplicate prompt);
  - a table of every supported conversion, marked exact or simplified.
- **Search:** a filter panel (file types, categories, dates), results grouped by document, highlighted matched terms, and links to the viewer.
- **Chat:**
  - a session list with search, rename and favorites;
  - streaming answers;
  - citation chips and source cards, plus a confidence badge;
  - feedback buttons, copy, and export to Markdown or JSON.
- **Compare:** compare 2–5 documents, or one document with a file from your computer.
  - Tabs: Exact changes (side-by-side word diff), AI summary, Key values, Sections, and Similarity for 3 or more documents.
  - Choose Auto, Versions or Different documents.
  - Picking the same file twice shows a 3-second popup.
  - Recent comparisons, export to PDF, DOCX or MD, and share links.
- **Workspaces and knowledge bases:** create them and manage their members.

### Administration & settings
- **Admin, Usage tab:** KPI tiles; daily token and cost charts; tables by model and by operation; top users.
- **Admin, Feedback tab:** satisfaction rate and recent comments.
- **Admin, Audit tab:** the activity log.
- **Users:** role, status and unlock controls.
- **Settings:**
  - Organization tab: overview, invitations and members;
  - Notifications tab: preference matrix;
  - profile and password.

---

## 11. Security

- **JWT secret validation:** outside development, the app **refuses to start** if `JWT_SECRET_KEY` is missing or weak.
- **Password storage:** bcrypt hashes, a password policy enforced on both client and server, and refresh-token rotation and revocation.
- **Brute-force protection:** sliding-window rate limits on authentication endpoints, plus account lockout after repeated failures.
- **Enumeration-safe flows:** forgot-password always returns the same response.
- **Single-use tokens:** password-reset and invitation tokens are hashed at rest and expire.
- **OAuth:** a one-time code exchange, so tokens never travel in URLs.
- **Upload safety:**
  - file type is checked by signature and extension, and size is limited;
  - XML is parsed with `defusedxml`;
  - filenames are sanitized for storage.
- **Conversion safety:**
  - input is checked by extension and file signature;
  - HTML and Markdown are reduced to an allow-list of tags and attributes: scripts, event handlers, frames and every external resource are removed, so rendering never reaches the network or the server's disk;
  - SVG files lose scripts, event handlers and any non-inline reference before rendering;
  - ODF XML is parsed without entities, DTDs or network access, with a size limit;
  - text that looks like a spreadsheet formula stays text;
  - Office runs with macros disabled;
  - converted files are only readable by the person who converted them, and expire.
- **Tenant isolation:** every query is limited to the caller's authorized document scope.
- **Safe redirects:** the frontend only follows same-origin relative `next` paths.
- **Audit trail:** administrative and security events are written to `audit_logs`.

---

## 12. Observability & operations

- **Structured logging:** set `LOG_FORMAT=json` for one JSON object per line, including the request ID. `LOG_LEVEL` controls verbosity.
- **Request correlation:** `X-Request-ID` is accepted or generated, and echoed back on every response.
- **Health probes:**
  - `GET /health` checks liveness.
  - `GET /health/ready` checks readiness: database connectivity and latency, the current migration revision, and the vector store when it is enabled.
- **Usage metering:** the `llm_usage` table records every LLM call's tokens, cost and latency.
- **Hosting:** the server binds to `BACKEND_HOST`:`PORT`/`BACKEND_PORT`, so it runs on hosted platforms that inject `PORT`.

---

## 13. API reference

All routes are prefixed with `/api/v1` unless noted. Interactive documentation is served at `http://127.0.0.1:8002/docs`.

| Group | Endpoints |
|---|---|
| **Auth** | `POST /auth/register` · `POST /auth/login` · `POST /auth/refresh` · `POST /auth/logout` · `GET /auth/me` · `PUT /auth/me/password` · `POST /auth/me/avatar` · `POST /auth/forgot-password` · `POST /auth/reset-password/verify` · `POST /auth/reset-password` · `GET /auth/oauth/{provider}/start` · `GET /auth/oauth/{provider}/callback` · `POST /auth/oauth/exchange` |
| **Users** | `GET /users/` (filters, `X-Total-Count`) · `PATCH /users/{id}` (active, unlock; role is admin-only) |
| **Roles** (admin only) | `GET /users/roles` (roles, member counts, `can_change_roles`) · `PUT /users/{id}/role` `{role}` · `PUT /users/by-email/role` `{email, role}` · `POST /users/{id}/make-admin` · `make-manager` · `make-user` · `POST /users/by-email/make-admin` · `make-manager` · `make-user` `{email}` |
| **Organizations** | `GET/POST/PATCH /organizations/current` · `POST /organizations/leave` · `DELETE /organizations/members/{id}` · invitations: list, create, resend, revoke · `GET /organizations/invitations/{token}` (public preview) · accept |
| **Workspaces / KBs** | CRUD for `/workspaces` and members · CRUD for `/knowledge-bases` |
| **Documents** | `GET /documents/` · `GET /documents/{id}` · `/status` · `/chunks` · `/pages/{n}/image` · `/highlights` · `POST /reprocess` · `GET /download` · `PATCH` · `DELETE` · `GET /versions` · version download |
| **Upload** | `POST /documents/upload` (`allow_duplicate`) · `POST /documents/{id}/versions` |
| **Convert** (any signed-in user) | `GET /convert/formats` (every route, and whether it is exact here) · `POST /convert` (multipart `file` + `target`) · `GET /convert/results/{id}` · `GET /convert/results/{id}/download` · `POST /convert/results/{id}/documents` (`workspace_id`, `allow_duplicate`) · `DELETE /convert/results/{id}` |
| **Search** | `POST /search/` · `GET /search/facets` |
| **Chat** | `POST /chat/` · `POST /chat/stream` (SSE: `meta`, `token`, `done`, `error`) · `GET /chat/sessions?q=` · rename · messages · export (`markdown`/`json`) · `PUT …/messages/{id}/feedback` · favorite · delete |
| **Summaries** | `POST/GET /summaries/documents/{id}` (`brief` · `detailed` · `executive`) |
| **Comparison** | `POST /comparison/` · `POST /comparison/stream` (SSE: `analysis`, `meta`, `token`, `done`, `error`) · `document_ids` (2–5), `focus`, `mode` (`auto`/`versions`/`topics`) · `POST /comparison/file` and `/file/stream` (multipart `file` + `document_id`; the file is not stored) · `GET /comparison/saved` · `GET`/`PATCH` (`is_shared`, `title`)/`DELETE /comparison/saved/{id}` · `GET /comparison/saved/{id}/export?format=pdf\|docx\|md` |
| **Notifications** | `GET /notifications/` · `GET /notifications/unread-count` · mark read · read-all · delete · `GET/PUT /notifications/preferences` |
| **Admin** | `GET /admin/analytics` · `GET /admin/usage?days=` · `GET /admin/feedback` · `GET /admin/audit` |
| **Health** (no prefix) | `GET /health` · `GET /health/ready` |

---

## 14. Configuration

All settings live in a single `.env` file at the repository root. Copy `.env.example` and fill in the values. **Never commit real secrets.**

| Group | Keys |
|---|---|
| App | `APP_NAME`, `APP_ENV` (`development` / `production`), `DEBUG`, `LOG_LEVEL`, `LOG_FORMAT` |
| Server & URLs | `BACKEND_HOST`, `BACKEND_PORT`, `BACKEND_URL`, `FRONTEND_URL` (used in email links), `CORS_ORIGINS` |
| Database | `DATABASE_URL` |
| Auth | `JWT_SECRET_KEY` (strong and random; required in production), `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `REFRESH_TOKEN_EXPIRE_DAYS` |
| Account security | `RATE_LIMIT_ENABLED`, `AUTH_RATE_LIMIT_PER_MINUTE`, `LOGIN_MAX_FAILED_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`, `PASSWORD_RESET_TOKEN_MINUTES`, `INVITATION_EXPIRE_DAYS` |
| OAuth | `GOOGLE_CLIENT_ID/SECRET`, `MICROSOFT_CLIENT_ID/SECRET/TENANT_ID`, `GITHUB_CLIENT_ID/SECRET`, `GITHUB_REDIRECT_URI` |
| Storage | `UPLOAD_DIR`, `EXTRACTED_DIR`, `PROCESSED_DIR`, `MAX_UPLOAD_SIZE_MB` |
| LLM | `LLM_PROVIDER`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `OLLAMA_BASE_URL`, `OLLAMA_LLM_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_TOKENS` |
| Embeddings | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `OLLAMA_EMBEDDING_MODEL` |
| Retrieval | `VECTOR_STORE`, `CHUNK_SIZE`, `CHUNK_OVERLAP`, `TOP_K`, `RETRIEVAL_CANDIDATES`, `RERANKER_ENABLED`, `RERANKER_MODEL`, `RERANK_TOP_K`, `QUERY_REWRITE_ENABLED` |
| ChromaDB | `CHROMA_MODE` (`embedded` / `http`), `CHROMA_PERSIST_DIRECTORY`, `CHROMA_COLLECTION_NAME`, `CHROMA_HOST`, `CHROMA_PORT`, `CHROMA_SSL` |
| OCR | `OCR_ENABLED`, `OCR_MIN_PAGE_CHARS`, `OCR_MAX_PAGES` |
| Images | `IMAGE_DESCRIPTION_ENABLED`, `OPENAI_MODEL_FOR_IMAGE` |
| File conversion | `CONVERSION_OFFICE_ENGINE` (`auto` / `libreoffice` / `msoffice` / `none`), `MAX_CONVERSION_SIZE_MB`, `CONVERSION_RESULT_TTL_MINUTES`, `CONVERSION_DIR` |
| Jobs | `TASK_QUEUE` (`thread` / `celery`) |
| Email | `EMAIL_PROVIDER` (`console` / `smtp`), `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL` |

The frontend reads `NEXT_PUBLIC_API_URL` (default `http://127.0.0.1:8002`).

---

## 15. Getting started

### Prerequisites
- Python 3.11 or later
- Node.js 20 or later
- A PostgreSQL database (Neon works out of the box). For local experiments, a SQLite `DATABASE_URL` is enough.
- An API key for your chosen LLM provider, or a local Ollama install.
- Optional: Redis, only if you use Celery.
- Optional: LibreOffice, for exact Word/Excel/PowerPoint/OpenDocument conversions on the **Convert** page (on Windows, an installed Microsoft Office is used instead when LibreOffice is absent). Without either, conversions use the built-in converters and PPT files can't be converted.

### Backend

```bash
cd backend
python -m venv venv
venv\Scripts\activate            # Windows  (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
cp ../.env.example ../.env       # then edit the values
python fastapi_server.py         # http://127.0.0.1:8002  · migrations run on startup
```

Optional Celery worker (with `TASK_QUEUE=celery`):

```bash
celery -A app.workers.celery_app worker --loglevel=info
```

### Frontend

```bash
cd frontend
npm install
npm run dev                      # http://localhost:3000
```

First-run setup:

1. Register an account, and create an organization under **Settings → Organization**. Creating it does not make you an administrator.
2. Appoint the first administrator from the repository root:
   ```bash
   backend\venv\Scripts\python scripts\create_admin.py --email you@company.com   # --list shows accounts
   ```
3. The administrator invites colleagues (**Settings → Organization**) and assigns roles on the **Users** page.

---

## 16. Testing & quality

| Suite | Command | Scope |
|---|---|---|
| Backend unit and integration | `cd backend && pytest` | 210+ tests covering auth, accounts, documents, uploads, every file-conversion route, document comparison (diff, sections, key values, sharing, export), extractors, RAG pipeline, relevance, search filters, platform and migrations. They run against SQLite, with no external services. |
| Frontend unit | `cd frontend && npm test` | Vitest: the SSE parser, RAG helpers, formatting and search grouping |
| Frontend end-to-end | `npm run test:e2e` | Playwright on a production build (port 3107) with a mocked API: auth flows, streaming chat with feedback, notifications, the offline banner, duplicate uploads, file conversion, document comparison (including the same-file popup), search filters, the admin usage dashboard, and every page at phone, tablet and laptop widths |
| Types | `npm run typecheck` | `tsc --noEmit` |
| Lint | `npm run lint` | ESLint (Next.js core-web-vitals plus TypeScript), with zero warnings allowed |
| Build | `npm run build` | Production Next.js build |

The end-to-end tests use the installed Microsoft Edge by default. Set `E2E_CHANNEL=chrome` to use Chrome, or install bundled Chromium with `npx playwright install chromium`.

---

## 17. RAG evaluation

`backend/evaluation/run_eval.py` measures retrieval and answer quality against a labelled question set. To create your own set, copy `eval_set.example.json` to `eval_set.json` and edit it. Use the results to compare chunk sizes, embedding models and reranker settings before changing production.

| Metric | Meaning |
|---|---|
| `hit_rate` | The expected document was retrieved |
| `mrr` | Mean reciprocal rank of the expected document |
| `precision` | Share of retrieved documents that were expected |
| `decline_accuracy` | Unanswerable questions correctly declined |
| `answer_term_accuracy` | Answers containing the required terms (with `--answers`) |
| `citation_rate` | Answers that include citations (with `--answers`) |

```bash
cd backend
python evaluation/run_eval.py --user you@company.com                 # retrieval only
python evaluation/run_eval.py --user you@company.com --answers       # also generate & grade answers (calls the LLM)
python evaluation/run_eval.py --user you@company.com --cases path/to/set.json --limit 8
```

---

## 18. Roadmap

- [ ] Docker images and a working `docker-compose.yml` (backend, frontend, Postgres, ChromaDB, Redis)
- [ ] Detailed guides in `docs/`: API, architecture, file ingestion, setup
- [x] `scripts/create_admin.py`: appoints the first administrator
- [ ] `scripts/init_db.py`
- [ ] Clean up stray development files at the repository root
- [ ] Put the project under version control, with CI running every test suite above

---

<sub>KnowledgeSphere AI · Enterprise knowledge management with grounded, cited AI answers.</sub>
