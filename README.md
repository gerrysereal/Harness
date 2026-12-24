# Harness

**Harness** adalah platform asisten AI *self-hosted* multi-user yang menghubungkan berbagai model LLM lokal (Ollama, vLLM, LM Studio) maupun API pihak ketiga (*OpenAI-compatible*) ke dalam satu ruang kerja web dan gateway `/v1` yang hemat token, aman, dan ringan dijalankan di VPS/PaaS kecil (1–4 GB RAM).

---

## Arsitektur Sistem

```mermaid
flowchart LR
    U["Browser / CLI (OpenCode, Cursor, Cline)"] --> W["Web UI (Next.js 15, Tailwind, TS)"]
    U -->|"Bearer hrn_..."| A["API Gateway (FastAPI Async)"]
    W -->|"Cookie + CSRF + SSE"| A
    A --> DB[("PostgreSQL 16 (Alembic 0001..0012)")]
    A --> G["Advanced AI Guard + Cooldown"]
    A --> C["5-Layer Cache (Exact, Semantic, Context, KV, Tool)"]
    A --> R["Intelligent Router + Fallback Chain"]
    A --> K["Hybrid RAG (BM25 + Char-Trigram)"]
    R --> LLM["LLM Lokal (Ollama) / Provider OpenAI-Compatible / BYOK"]
    A --> MCP["Remote MCP Hub (Streamable HTTP Sandbox)"]
```

### Stack Teknologi
- **Frontend (`apps/web`)**: Next.js 15 (App Router), React 19, TypeScript strict, Tailwind CSS v4, Vitest.
- **Backend (`apps/api`)**: FastAPI (async), Pydantic v2, SQLAlchemy 2 (async), Alembic, httpx, pytest, ruff, mypy.
- **Database**: PostgreSQL 16 (SQLite in-memory untuk unit test).
- **UI & Lokalisasi**: Bahasa Indonesia (default) & Bahasa Inggris (`ID | EN`), Mode Gelap/Terang, responsif mobile-first.

---

## Fitur Utama

### 1. Multi-Provider, Auto-Sync & BYOK (Bring Your Own Key)
- **Provider Auto-Sync**: hubungkan server Ollama atau endpoint OpenAI-compatible (`/v1/models`) di Panel Admin, sinkronisasi otomatis berkala, serta impor model multi-pilih yang dikelompokkan otomatis (`Model DeepSeek`, `Model Qwen`, `Model GLM`, dll.).
- **BYOK Per User (`/my-models`)**: setiap pengguna bisa menambahkan endpoint & API key pribadi yang terenkripsi (Fernet) dan terisolasi ketat per `user_id` (*zero-IDOR*) dengan proteksi anti-SSRF.
- **Gateway OpenAI-Compatible (`/v1/chat/completions`, `/v1/models`)**: kunci API pribadi (`hrn_...`) untuk dipakai langsung di OpenCode, Cursor, Cline, atau script internal.

### 2. Intelligent Model Router & Fallback Chain
- Mode virtual **`Auto (Smart Router)`** di web chat dan `/v1` (`"model": "auto"`).
- Klasifikasi prompt `< 1 ms` tanpa memanggil LLM tambahan ke 4 tier: **`fast`**, **`code`**, **`reasoning`**, dan **`vision`**.
- **Automatic Fallback Chain**: jika model utama gagal sebelum mengeluarkan teks, permintaan otomatis dialihkan ke model cadangan di konfigurasi Admin.

### 3. Advanced 5-Layer Cache & Hemat Token
- **Exact Response Cache**: LRU + TTL (`0` token untuk query identik).
- **Lightweight Semantic Cache**: cosine similarity TF-IDF + char 3-gram (`< 2 ms`, 0 beban RAM ML) untuk pertanyaan mirip.
- **Context Summary Cache**: ringkasan history panjang (`conversations.context_summary`) disimpan di PostgreSQL dan dipakai ulang antar-turn.
- **Provider Prompt Cache Telemetry**: membaca `prompt_tokens_details.cached_tokens` / `prompt_cache_hit_tokens` dari OpenAI/DeepSeek untuk pelaporan KV-cache dan perhitungan biaya diskon.
- **Tool Result Cache**: cache hasil tool MCP *read-only* (seperti `audit_web_target` dan `validate_sql_schema`).
- **Kontrol Effort (`Low | Med | High`) + Kompresi Deterministik**: membuang ANSI/duplikat tanpa merusak indentasi kode serta *Smart MCP Schema Pruning* agar schema tool yang tidak relevan tidak membebani prompt.

### 4. Advanced AI Guard & Audit Privasi
- **Redaksi Rahasia & PII Indonesia**: mendeteksi & menyensor API key, JWT, private key, kartu Luhn, **NIK KTP 16 digit**, **NPWP**, dan **Nomor HP Indonesia** (dengan allowlist placeholder seperti `your_password` agar contoh kode tidak rusak).
- **Custom Blocklist & Deteksi Prompt Injection (ID/EN)**: mode `off`, `warn`, atau `block`.
- **Prompt Injection Cooldown**: throttler *sliding-window* HTTP `429` saat terjadi percobaan injection berulang, sekaligus menonaktifkan pesan terblokir agar tidak meracuni turn berikutnya.
- **Log Insiden Tanpa Data Mentah (`/admin/guard/incidents`)**: hanya menyimpan metadata (`action`, `categories`, `rules`, `severity`, `source`), **tidak pernah menyimpan isi prompt atau secret mentah**.
- **Endpoint Guard Mandiri**: `POST /v1/guard/check` dapat dipanggil aplikasi lain via API key.

### 5. Knowledge Base & Hybrid RAG Engine (`/kb`)
- **Koleksi Pribadi & Global**: user membuat koleksi privat (*zero-IDOR*); Admin dapat membuat koleksi **Global** yang dapat dibaca semua user.
- **Ingest Catatan & Upload Dokumen**: dukung Markdown/teks langsung maupun PDF, DOCX, TXT, CSV, dan file kode; PII/secret disensor sebelum chunk disimpan.
- **Hybrid BM25 + Char-Trigram Retrieval (`< 10 ms`)**: tahan variasi morfologi bahasa Indonesia/Inggris, seluruh potongan teks dibungkus `<untrusted_data>`, dilengkapi sitasi `[KB-1]`, `[KB-2]` di UI chat.

### 6. Agent Orchestration Engine (`Agent: ON`)
- Mode opsional **Plan → Execute → Verify** per pesan (default OFF agar chat standar tetap cepat & hemat).
- Batas keras maks 3 sub-tugas + batas token per langkah + *live step tracker* di UI + pencatatan penuh token & biaya USD (`source: "agent"`).

### 7. Usage, Budget, Cost Intelligence & Eval QA
- **Cost Intelligence (`/usage` & Admin)**: konfigurasi harga per model (`$/1M input`, `$/1M cached`, `$/1M output`), perhitungan biaya dengan diskon cached token, dan pembatasan **Daily Cost Limit (`$`)** per user (otomatis HTTP `429` saat melebihi budget).
- **Evaluation & QA Engine (`Admin → Eval & QA`)**: benchmark multi-model deterministik (skor fakta/keyword, bebas halusinasi/kata terlarang, kebersihan AI Guard, latency, total token, dan biaya USD) lengkap dengan **Suite Starter** dan leaderboard perbandingan.

### 8. Multimodal, Lampiran & Remote MCP Sandbox
- Unggah berkas (PDF, DOCX, TXT, kode) dan gambar/screenshot (pilih file, *drag-and-drop*, atau `Ctrl+V` langsung) dengan validasi *magic bytes*.
- Integrasi **Remote MCP Server (Streamable HTTP)** dengan kontrol akses per role (`Semua User` vs `Admin Saja`), filter stream XML tool-call untuk model lokal (mis. Qwen3/Ollama), dan jaminan sintesis jawaban akhir.

---

## Kelebihan & Kekurangan

### Kelebihan
1. **Sangat Ringan di Server Kecil (1–4 GB RAM)** — Semantic cache, hybrid RAG (BM25 + trigram), AI Guard, dan router seluruhnya deterministik dalam Python tanpa memuat model PyTorch/embedding ratusan MB–GB ke RAM.
2. **Hemat Token & Transparan Secara Biaya** — 5 lapis cache, kompresi deterministik ramah KV-cache, pruning schema MCP, mode effort `Low/Med/High`, serta kalkulasi biaya USD lengkap dengan diskon cached token dan batas harian per user.
3. **Desain Keamanan & Privasi Ketat** — Enkripsi API key (Fernet), sesi cookie `HttpOnly` + CSRF, *zero-IDOR* di seluruh resource user (chat, file, BYOK, KB), anti-SSRF pada semua URL pengguna, tidak ada eksekusi shell/kode di aplikasi inti, dan log insiden AI Guard tanpa pernah menyimpan teks mentah.
4. **Fleksibel untuk Tim Maupun Pribadi** — Bisa menggabungkan LLM lokal gratis (Ollama) dan API cloud dalam satu UI, mendukung BYOK per user, sekaligus berperan sebagai gateway OpenAI `/v1` untuk IDE/CLI (*vibe coding*).
5. **Teruji & Siap Produksi** — Migrasi Alembic otomatis saat startup produksi, healthcheck `/healthz` & `/readyz`, header keamanan ketat (`HSTS`, `CSP`, `COOP`, `CORP`), serta 43 backend test + 12 frontend test + strict `mypy`/`ruff`/`eslint`/`tsc`.

### Kekurangan & Batasan
1. **Cache & Rate Limiter Bersifat *In-Process*** — Exact cache, semantic cache, tool cache, antrean model, dan cooldown AI Guard disimpan di memori proses API. Saat container restart nilainya ter-reset, dan jika ingin menjalankan banyak replika backend bersamaan diperlukan migrasi ke Redis.
2. **RAG & Semantic Cache Bukan Dense Vector Embedding** — Hybrid BM25 + char-trigram sangat cepat dan akurat untuk istilah teknis/kode/SOP, tetapi kalah menangkap sinonim abstrak atau terjemahan lintas-bahasa dibanding *neural embedding* + `pgvector`.
3. **Mode Agent Belum Memanggil Tool MCP Secara Otonom** — Fase `Plan → Execute → Verify` sengaja berjalan tanpa eksekusi tool eksternal untuk mencegah loop tak terbatas dan ledakan biaya; untuk audit menggunakan tool MCP sandbox, gunakan mode standar (`Agent: OFF`).
4. **Penyimpanan File Upload Berbasis Disk Lokal** — Cocok untuk VPS/PaaS satu node dengan volume persisten; untuk arsitektur *multi-instance* perlu dipindahkan ke S3/R2/MinIO.
5. **Evaluasi QA Masih Deterministik (Berbasis Aturan & Keyword)** — Sangat cepat, konsisten, dan gratis (`$0` biaya judge), tetapi belum menilai nuansa gaya bahasa atau kualitas penalaran kompleks seperti *LLM-as-a-Judge*.
6. **Tidak Ada Eksekusi Kode Bawaan di Core App** — Demi keamanan multi-user publik, Harness tidak menjalankan kode user secara lokal; semua aksi eksternal/audit harus didelegasikan ke server MCP sandbox terpisah.

---

## Menjalankan Secara Lokal

### Opsi A — Docker Compose (Tercepat)
```bash
cp .env.example .env
# Isi APP_SECRET_KEY, MODEL_KEY_ENCRYPTION_KEY, dan ADMIN_BOOTSTRAP_EMAIL di .env
docker compose up --build
```
- **Web UI**: `http://localhost:3000` (health: `/api/health`)
- **API**: `http://localhost:8000` (health: `/healthz`, `/readyz`)

### Opsi B — Development Manual (Windows / Linux / macOS)

**Backend (`apps/api`)**:
```powershell
cd d:\harness\apps\api
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

**Frontend (`apps/web`)**:
```powershell
cd d:\harness
pnpm install
pnpm --filter @harness/web dev
```

---

## Variabel Environment Utama

| Variabel | Service | Keterangan |
| :--- | :--- | :--- |
| `APP_ENV` | API | `development` atau `production` (mode produksi memaksa validasi secret & auto-migrate Alembic) |
| `DATABASE_URL` | API | Connection string PostgreSQL (`postgresql+asyncpg://...` atau `postgresql://...`) |
| `APP_SECRET_KEY` | API | Minimal 24 karakter acak untuk penandatanganan sesi |
| `MODEL_KEY_ENCRYPTION_KEY` | API | Kunci Fernet (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `ADMIN_BOOTSTRAP_EMAIL` | API | Email yang otomatis dipromosikan menjadi `admin` saat signup/login |
| `CORS_ORIGINS` | API | Daftar origin frontend dipisah koma (mis. `https://conduplex.my.id`) |
| `COOKIE_DOMAIN` | API | Domain bersama untuk cookie lintas subdomain (mis. `.conduplex.my.id`) |
| `NEXT_PUBLIC_API_URL` | Web | URL publik API (mis. `https://api.conduplex.my.id`) |

---

## Ringkasan Endpoint Penting

- **Auth & User**: `POST /auth/signup`, `POST /auth/login`, `GET /auth/me`, `GET /users/me/export`, `DELETE /users/me`
- **Chat & Agent**: `POST /conversations/{id}/chat` (SSE: `meta`, `rag_sources`, `agent_step`, `tool_call`, `tool_result`, `guard`, `reasoning`, `delta`, `done`), `POST /conversations/{id}/regenerate`
- **Knowledge Base**: `GET/POST/DELETE /kb/collections`, `POST /kb/collections/{id}/notes`, `POST /kb/collections/{id}/files`, `POST /kb/search`
- **BYOK & Keys**: `GET/POST/DELETE /my-models`, `POST /my-models/batch`, `GET/POST/DELETE /api-keys`
- **OpenAI Gateway & Guard**: `GET /v1/models`, `POST /v1/chat/completions`, `POST /v1/guard/check`
- **Admin**: `/admin/providers`, `/admin/models`, `/admin/mcp-servers`, `/admin/optimizer`, `/admin/router`, `/admin/guard`, `/admin/guard/incidents`, `/admin/evals/suites`, `/admin/evals/runs`, `/admin/users`, `/admin/usage`

---

## Verifikasi & Quality Gate

```powershell
# Backend (lint, static typing, seluruh 43 test)
cd d:\harness\apps\api
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe -q

# Frontend (eslint, typecheck, 12 vitest, production build)
cd d:\harness
pnpm lint:web
pnpm typecheck:web
pnpm test:web
pnpm build:web
```

---

## Operasional & Dokumentasi Tambahan
- Panduan deployment & reverse proxy SSE: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- Daftar periksa keamanan: [docs/SECURITY.md](docs/SECURITY.md)
- Skrip backup & restore database: `scripts/backup.sh`, `scripts/restore.sh`
