# Harness

**Harness** adalah platform asisten AI *self-hosted* multi-user yang menghubungkan berbagai model LLM lokal (Ollama, vLLM, LM Studio) maupun API pihak ketiga (*OpenAI-compatible*) ke dalam satu ruang kerja web dan gateway `/v1` yang hemat token, aman, tahan timeout, dan ringan dijalankan di VPS/PaaS kecil (1–4 GB RAM).

---

## Arsitektur Sistem

```mermaid
flowchart LR
    U["Browser / CLI (OpenCode, Cursor, Cline)"] --> W["Web UI (Next.js 15, Tailwind, TS)"]
    U -->|"Bearer hrn_..."| A["API Gateway (FastAPI Async)"]
    W -->|"Cookie + CSRF + SSE (5s keepalive)"| A
    A --> DB[("PostgreSQL 16 (Alembic 0001..0012)")]
    A --> G["Advanced AI Guard + Cooldown"]
    A --> C["5-Layer Cache (Exact, Semantic, Context, KV, Tool)"]
    A --> R["Smart Router + Circuit Breaker + Queue Spillover"]
    A --> K["Hybrid RAG (BM25 + Char-Trigram)"]
    R --> LLM["LLM Lokal (Ollama) / Provider OpenAI-Compatible / BYOK"]
    A --> MCP["Remote MCP Hub (Streamable HTTP Sandbox)"]
```

### Stack Teknologi
- **Frontend (`apps/web`)**: Next.js 15 (App Router), React 19, TypeScript strict, Tailwind CSS v4, Vitest.
- **Backend (`apps/api`)**: FastAPI (async), Pydantic v2, SQLAlchemy 2 (async), Alembic, httpx, pytest, ruff, mypy.
- **Database**: PostgreSQL 16 (SQLite in-memory untuk unit test).
- **UI & Lokalisasi**: Desain editorial minimalis (*no AI slop*), Bahasa Indonesia (default) & Bahasa Inggris (`ID | EN`), Mode Gelap/Terang, responsif mobile-first.

### Struktur Direktori
```text
.
├── apps/
│   ├── api/                 # Backend FastAPI, Alembic (0001..0012), RAG, Guard, Router, Eval QA
│   └── web/                 # Frontend Next.js 15 (Landing, Chat, /kb, /usage, /keys, /my-models, /admin)
├── docs/                    # Panduan deployment & checklist keamanan
├── scripts/                 # Skrip backup & restore PostgreSQL
└── docker-compose.yml       # Menjalankan PostgreSQL + API + Web sekaligus
```

---

## Fitur Utama

### 1. Multi-Provider, Auto-Sync & BYOK (Bring Your Own Key)
- **Provider Auto-Sync**: hubungkan server Ollama atau endpoint OpenAI-compatible (`/v1/models`) di Panel Admin, sinkronisasi otomatis berkala, impor model multi-pilih yang dikelompokkan otomatis (`Model DeepSeek`, `Model Qwen`, `Model GLM`, dll.), dan pengaturan **`conc` (`concurrency_limit`)** langsung per model.
- **BYOK Per User (`/my-models`)**: setiap pengguna bisa menambahkan endpoint & API key pribadi yang terenkripsi (Fernet) dan terisolasi ketat per `user_id` (*zero-IDOR*) dengan proteksi anti-SSRF.
- **Gateway OpenAI-Compatible (`/v1/chat/completions`, `/v1/models`)**: kunci API pribadi (`hrn_...`) untuk dipakai langsung di OpenCode, Cursor, Cline, atau script internal.

### 2. Intelligent Model Router, Circuit Breaker & Anti-Antre
- Mode virtual **`Auto (Smart Router)`** di web chat dan `/v1` (`"model": "auto"`).
- Klasifikasi prompt `< 1 ms` tanpa memanggil LLM tambahan ke 4 tier: **`fast`**, **`code`**, **`reasoning`**, dan **`vision`**.
- **Runtime Circuit Breaker (`ModelHealthTracker`)**: memantau error/timeout dan latency tiap model secara *real-time*; model yang bermasalah otomatis masuk cooldown (60–180 detik) dan status stabilitasnya terlihat di **Admin → MCP & Cache**.
- **Auto-Fallback Model Stabil**: otomatis memilih model cadangan yang sehat dan berbeda host/provider (mis. lokal ↔ cloud) jika model utama gagal/timeout, bahkan tanpa harus mengisi daftar fallback secara manual.
- **Auto-Pindah Saat Antrean Penuh (*Busy-Queue Spillover*)**: ketika model lokal dengan `concurrency_limit = 1` (seperti Ollama CPU) sedang dipakai user lain, permintaan user berikutnya langsung dialihkan ke model cadangan yang kosong & stabil (`0` detik tunggu) dengan badge `Auto-pindah (antrean penuh) → <model>`.
- **Streaming Tahan Timeout**: keepalive SSE setiap `5` detik, read-timeout `65` detik, deteksi error JSON di dalam stream SSE maupun non-SSE HTTP 200, pelestarian output `reasoning` bila token habis saat berpikir, serta tombol 1-klik **`Coba lagi`** di UI.

### 3. Advanced 5-Layer Cache & Hemat Token
- **Exact Response Cache**: LRU + TTL (`0` token untuk query identik dalam akun dan konfigurasi yang sama).
- **Lightweight Semantic Cache**: cosine similarity TF-IDF + char 3-gram (`< 2 ms`, 0 beban RAM ML) untuk pertanyaan mirip.
- **Profil coding API opt-in**: gunakan base URL `/v1/compact` untuk deduplikasi konteks coding yang identik, dengan [panduan Cline dan cara mengukur](docs/CODING_AGENT.md).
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

### 6. Agent Orchestration Engine (`Agent: ON` vs `OFF`)
| Mode | Alur Kerja | Kapan Digunakan |
| :--- | :--- | :--- |
| **`Agent: OFF` (Default)** | 1× panggilan langsung ke model + **MCP Tools aktif** + **Exact/Semantic Cache aktif** | Chat harian, coding/debugging cepat, audit MCP sandbox, paling hemat token & tercepat |
| **`Agent: ON`** | 3 fase otomatis: **Plan** (maks 3 sub-tugas) → **Execute** → **Verify & Sintesis** + *live step tracker* | Tugas kompleks multi-bagian (desain arsitektur, rencana migrasi, analisis dokumen/KB mendalam) |

### 7. Usage, Budget, Cost Intelligence & Eval QA
- **Cost Intelligence (`/usage` & Admin)**: konfigurasi harga per model (`$/1M input`, `$/1M cached`, `$/1M output`), perhitungan biaya dengan diskon cached token, dan pembatasan **Daily Cost Limit (`$`)** per user (otomatis HTTP `429` saat melebihi budget).
- **Evaluation & QA Engine (`Admin → Eval & QA`)**: benchmark multi-model deterministik (skor fakta/keyword, bebas halusinasi/kata terlarang, kebersihan AI Guard, latency, total token, dan biaya USD) lengkap dengan **Suite Starter (4 kasus)** dan leaderboard perbandingan.
- **QA evidence offline (CI)**: [laporan regression dan compact benchmark](docs/QA_WORKSPACE.md) per commit, tanpa panggilan model untuk benchmark.

### 8. Multimodal, Lampiran & Remote MCP Sandbox
- Unggah berkas (PDF, DOCX, TXT, kode) dan gambar/screenshot (pilih file, *drag-and-drop*, atau `Ctrl+V` langsung) dengan validasi *magic bytes*.
- Integrasi **Remote MCP Server (Streamable HTTP)** dengan kontrol akses per role (`Semua User` vs `Admin Saja`), filter stream XML tool-call untuk model lokal (mis. Qwen3/Ollama), dan jaminan sintesis jawaban akhir.

---

## Kelebihan & Kekurangan

### Kelebihan
1. **Sangat Ringan di Server Kecil (1–4 GB RAM)** — Semantic cache, hybrid RAG (BM25 + trigram), AI Guard, circuit breaker, dan router seluruhnya deterministik dalam Python tanpa memuat model PyTorch/embedding ratusan MB–GB ke RAM.
2. **Hemat Token & Transparan Secara Biaya** — 5 lapis cache, kompresi deterministik ramah KV-cache, pruning schema MCP, mode effort `Low/Med/High`, serta kalkulasi biaya USD lengkap dengan diskon cached token dan batas harian per user.
3. **Tahan Gangguan Upstream & Minim Antrean** — Circuit breaker otomatis melewati model yang sering error/timeout, *busy-queue spillover* mengalihkan user saat model lokal penuh, dan keepalive SSE 5 detik mencegah koneksi putus diam-diam di reverse proxy.
4. **Desain Keamanan & Privasi Ketat** — Enkripsi API key (Fernet), sesi cookie `HttpOnly` + CSRF, *zero-IDOR* di seluruh resource user (chat, file, BYOK, KB), anti-SSRF pada semua URL pengguna, tidak ada eksekusi shell/kode di aplikasi inti, dan log insiden AI Guard tanpa pernah menyimpan teks mentah.
5. **Fleksibel untuk Tim Maupun Pribadi** — Bisa menggabungkan LLM lokal gratis (Ollama) dan API cloud dalam satu UI, mendukung BYOK per user, sekaligus berperan sebagai gateway OpenAI `/v1` untuk IDE/CLI (*vibe coding*).
6. **Teruji & Self-hosted** — Migrasi Alembic otomatis, liveness `/healthz`, readiness database `/readyz`, header keamanan, serta pengujian dan lint/typecheck di [CI](https://github.com/gerrysereal/Harness/actions). Lihat [panduan deployment](docs/DEPLOYMENT.md) untuk validasi lingkungan produksi.

### Kekurangan & Batasan
1. **Cache, Circuit Breaker & Rate Limiter Bersifat *In-Process*** — Exact cache, semantic cache, tool cache, antrean model, status kesehatan model, dan cooldown AI Guard disimpan di memori proses API. Saat container restart nilainya ter-reset, dan untuk deployment *multi-replica* diperlukan migrasi ke Redis.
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

### Opsi B — Development Manual

**Backend (`apps/api`)**:
```bash
cd apps/api
python -m venv .venv
# Windows: .\.venv\Scripts\pip install -e ".[dev]"
# Linux/macOS: ./.venv/bin/pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

**Frontend (`apps/web`)**:
```bash
pnpm install
pnpm --filter @harness/web dev
```

---

## Variabel Environment Utama

| Variabel | Service | Default / Keterangan |
| :--- | :--- | :--- |
| `APP_ENV` | API | `development` atau `production` (mode produksi memaksa validasi secret & auto-migrate Alembic) |
| `DATABASE_URL` | API | Connection string PostgreSQL (`postgresql+asyncpg://...` atau `postgresql://...`) |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | API | 5 / 2, maksimum 7 koneksi runtime per worker |
| `DB_POOL_TIMEOUT_SEC` / `DB_CONNECT_TIMEOUT_SEC` | API | 5 / 5 detik untuk antrean pool dan koneksi PostgreSQL |
| `DB_READINESS_TIMEOUT_SEC` | API | 2 detik deadline pemeriksaan database |
| `APP_SECRET_KEY` | API | Minimal 24 karakter acak untuk penandatanganan sesi |
| `MODEL_KEY_ENCRYPTION_KEY` | API | Kunci Fernet (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `ADMIN_BOOTSTRAP_TOKEN` | API | Token bootstrap production acak minimal 32 karakter, kosongkan setelah admin pertama dibuat |
| `MAX_INFLIGHT_CHAT_REQUESTS` | API | Batas request chat aktif per worker (default 16, maksimal satu per user) |
| `ADMIN_BOOTSTRAP_EMAIL` | API | Email admin bootstrap; mode production wajib menyertakan token saat signup, tanpa promosi otomatis saat login |
| `CORS_ORIGINS` | API | Daftar origin frontend dipisah koma (mis. `https://conduplex.my.id`) |
| `COOKIE_DOMAIN` | API | Domain bersama untuk cookie lintas subdomain (mis. `.conduplex.my.id`) |
| `SSE_KEEPALIVE_SEC` | API | `5.0` detik — menjaga koneksi SSE tetap aktif di balik Nginx/Cloudflare/Runara |
| `NEXT_PUBLIC_API_URL` | Web | URL publik API (mis. `https://api.conduplex.my.id`) |

### Tips Konfigurasi Produksi
- Di **Admin → Model**, biarkan `conc = 1` untuk LLM lokal (Ollama CPU) agar server tidak OOM, dan naikkan `conc = 4`–`10` untuk model API cloud agar banyak user dapat chat bersamaan tanpa antre.
- Di **Admin → MCP & Cache**, pastikan **Auto-Fallback Model Stabil** dan **Auto-Pindah Saat Antrean Penuh** aktif (`ON`), dan opsional isi urutan prioritas **Fallback Chain**.

---

## Ringkasan Endpoint Penting

- **Auth & User**: `POST /auth/signup`, `POST /auth/login`, `GET /auth/me`, `GET /users/me/export`, `DELETE /users/me`
- **Chat & Agent**: `POST /conversations/{id}/chat` (SSE: `queued`, `meta`, `rag_sources`, `agent_step`, `tool_call`, `tool_result`, `guard`, `reasoning`, `delta`, `error`, `done`), `POST /conversations/{id}/regenerate`
- **Knowledge Base**: `GET/POST/DELETE /kb/collections`, `POST /kb/collections/{id}/notes`, `POST /kb/collections/{id}/files`, `POST /kb/search`
- **BYOK & Keys**: `GET/POST/DELETE /my-models`, `POST /my-models/batch`, `GET/POST/DELETE /api-keys`
- **OpenAI Gateway & Guard**: `GET /v1/models`, `POST /v1/chat/completions`, `POST /v1/guard/check`
- **Admin**: `/admin/providers`, `/admin/models`, `/admin/mcp-servers`, `/admin/optimizer`, `/admin/router`, `/admin/guard`, `/admin/guard/incidents`, `/admin/evals/suites`, `/admin/evals/runs`, `/admin/users`, `/admin/usage`

---

## Verifikasi & Quality Gate

```powershell
# Backend (lint, static typing, seluruh 46 test)
cd apps/api
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe app
.\.venv\Scripts\pytest.exe -q

# Frontend (eslint, typecheck, 12 vitest, production build)
cd ../..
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
