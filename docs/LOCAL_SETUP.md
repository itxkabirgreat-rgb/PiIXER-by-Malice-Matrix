# GRABPIC — Local Development Setup

## Prerequisites

- **Docker Engine + Docker Compose** (recommended for containerized setup) **OR** native Python 3.12+, Node.js 20/24+, PostgreSQL 17 with `pgvector`, and Redis 5+/7+.
- Never confuse **local development** (running GRABPIC on your machine) with **local photo storage** (`GRABPIC_LOCAL_STORAGE_PATH` on the backend host).

## Option 1: Docker Compose (Linux / macOS / Windows with Docker Desktop)

1. Copy environment template:
   - Linux/macOS: `cp .env.example .env`
   - Windows PowerShell: `Copy-Item .env.example .env`
2. Adjust `SECRET_KEY`, `TOKEN_ENCRYPTION_KEY`, and `PUBLIC_BASE_URL` in `.env`.
3. Start all services with persistent volumes:
   ```bash
   docker compose up -d --build
   ```
   Optional reverse proxy:
   ```bash
   docker compose --profile proxy up -d --build
   ```
4. Verify:
   - Frontend: `http://localhost:3000`
   - Backend health: `http://localhost:8000/health`
   - Swagger UI (dev only): `http://localhost:8000/docs`

## Option 2: Native Windows PowerShell (No Docker / Hyper-V Required)

1. Ensure local PostgreSQL 17 + `pgvector` and Redis are running (included helper if tools are provisioned in `~/.local/grabpic-tools`):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\dev-services.ps1 -Action start
   ```
2. Setup and migrate backend:
   ```powershell
   cd backend
   py -3.12 -m uv venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   .\.venv\Scripts\alembic.exe upgrade head
   .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --loop app.core.loop:create_selector_event_loop
   ```
3. In a second terminal, start the Next.js frontend:
   ```powershell
   cd frontend
   npm.cmd install
   npm.cmd run dev
   ```

## Option 3: Native Linux / macOS

1. Start PostgreSQL (with `pgvector` extension enabled) and Redis, and update `DATABASE_URL` and `REDIS_URL` in `.env`.
2. Backend:
   ```bash
   cd backend
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   alembic upgrade head
   uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. Frontend:
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
