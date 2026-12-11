# GRABPIC — AI-Powered Event Photograph Retrieval Platform

**Current Milestone:** Phase 2 indexing and event-scoped selfie search are implemented with minimal attendee and organizer workflows. Final runtime gates, labeled-pair calibration, and performance benchmarks remain unverified; see PHASE2_COMPLETION_REPORT.md.

---

## Core Concepts (Read First)

- **Local Development vs. Local Photo Storage:**
  - *Local development* runs GRABPIC services on your workstation.
  - *Local photo storage* (`GRABPIC_LOCAL_STORAGE_PATH`) stores event photos on the filesystem of the **computer or Docker host running the backend API** — **not** the attendee or organizer's browser device.
- **Cloud Object Storage (Cloudflare R2 / S3-Compatible):**
  - Optional private bucket storage configured per event. GRABPIC never requires a paid cloud account; Local Storage works completely standalone.
  - Cloud storage beyond free tier quotas incurs provider charges; GRABPIC tracks usage and displays configurable threshold warnings.
- **Public Deployment:**
  - Configure `PUBLIC_BASE_URL` to your HTTPS domain or public tunnel URL so generated QR codes never point to `localhost` when scanned from attendee smartphones.

---

## Repository Structure

```text
c:\Pixer\ (GRABPIC)
├── frontend/                  # Next.js 15, React 19, TypeScript, Tailwind CSS, Zod, RHF
├── backend/                   # FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL + pgvector, Pillow, OpenCV
├── infrastructure/
│   ├── docker/                # backend.Dockerfile, frontend.Dockerfile
│   └── nginx/                 # nginx.conf reverse proxy
├── scripts/                   # Local service management scripts
├── docs/                      # Architecture, API, Database, Storage, Security, Handoff docs
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## Setup & Startup Commands

### 1. Docker Compose (Recommended where Docker Engine is installed)

#### Windows PowerShell
```powershell
Copy-Item .env.example .env
# Fetch pinned, checksum-verified ONNX weights before building the backend image
python .\backend\scripts\download_vision_models.py
# Edit .env to set SECRET_KEY, TOKEN_ENCRYPTION_KEY, and PUBLIC_BASE_URL
docker compose up -d --build
```

#### Linux / macOS
```bash
cp .env.example .env
# Fetch pinned, checksum-verified ONNX weights before building the backend image
python backend/scripts/download_vision_models.py
# Edit .env to set SECRET_KEY, TOKEN_ENCRYPTION_KEY, and PUBLIC_BASE_URL
docker compose up -d --build
```

Optional Nginx reverse proxy (`http://localhost:8080`):
```bash
docker compose --profile proxy up -d --build
```

### 2. Native Local Development (Windows PowerShell)

```powershell
# 1. Copy environment template
Copy-Item .env.example .env

# 2. Start local PostgreSQL 17 + pgvector and Redis (if provisioned via local tools)
powershell -ExecutionPolicy Bypass -File .\scripts\dev-services.ps1 -Action start

# 3. Backend setup, migrations, and API server
# Download pinned model weights from the repository root first
python .\backend\scripts\download_vision_models.py
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --loop app.core.loop:create_selector_event_loop

# 4. In a second PowerShell window - start the background indexer
cd backend
.venv/Scripts/celery.exe -A app.core.celery_app:celery_app worker -Q grabpic_phase2_jobs --pool=solo -l info

# 5. In a third PowerShell window - start recovery and privacy cleanup
cd backend
.venv/Scripts/celery.exe -A app.core.celery_app:celery_app beat -l info

# 6. In another PowerShell window - frontend setup and dev server
cd frontend
npm.cmd install
npm.cmd run dev
```

### 3. Native Local Development (Linux / macOS)

```bash
cp .env.example .env
python backend/scripts/download_vision_models.py
# Ensure PostgreSQL (with pgvector extension) and Redis are running on localhost:5432 and 6379

cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000

# In a second terminal, start a Celery worker from backend/:
celery -A app.core.celery_app:celery_app worker -Q grabpic_phase2_jobs --concurrency=2 -l info

# In a third terminal, start the recovery/privacy scheduler from backend/:
celery -A app.core.celery_app:celery_app beat -l info

# In another terminal:
cd frontend
npm install
npm run dev
```

---

## Verification Commands

### Backend
```bash
cd backend
ruff check app migrations tests
pytest -v --cov=app --cov-report=term-missing
```

### Frontend
```bash
cd frontend
npx tsc --noEmit
npm run lint
npm test
npm run build
npx playwright test
```

---

## Documentation Index

- [Architecture](docs/PHASE1_ARCHITECTURE.md)
- [Implementation Plan](docs/PHASE1_IMPLEMENTATION_PLAN.md)
- [Test Strategy](docs/PHASE1_TEST_STRATEGY.md)
- [Decisions & Constraints](docs/PHASE1_DECISIONS.md)
- [Dual Storage](docs/STORAGE.md)
- [Database & Migrations](docs/DATABASE.md)
- [API Reference](docs/API.md)
- [Local Setup](docs/LOCAL_SETUP.md)
- [Cloud & R2 Setup](docs/CLOUD_SETUP.md)
- [Security Controls](docs/SECURITY.md)
- [Phase 2 Completion Report](PHASE2_COMPLETION_REPORT.md)
- [Phase 2 Benchmarks](docs/PHASE2_BENCHMARKS.md)
- [Phase 2 Handoff](docs/PHASE2_HANDOFF.md)
