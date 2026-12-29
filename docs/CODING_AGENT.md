# Profil API untuk coding agent (opsional)

Untuk Cline/OpenCode/Cursor, pilih base URL `https://<host-api>/v1/compact`
dengan API key Harness dan model ID yang sama. Endpoint models dan chat
completions tetap kompatibel. Base URL `/v1` yang lama tetap berlaku; berpindah
kembali ke sana tidak membutuhkan migrasi atau API key baru.

Profil compact menghindari replay response cache (termasuk tool-like text dari
client lama) dan memproses AI Guard sebelum optimasi. Hanya dua jenis konteks
besar berulang yang dikurangi, jika pengaturan Compress Context admin aktif:
- Metadata workspace Cline yang identik dalam blok terminal
  `<environment_details>`: section visible files, open tabs, file list,
  dan Git remote URLs. Section berubah atau tidak dikenal tetap utuh.
- Hasil native tool read-only identik dengan nama tool dan string arguments
  yang sama: read_file/read_files/list_files/list_code_definition_names/search_files.

Salinan penuh pertama tetap berada dalam permintaan. Salinan berikutnya
mendapat penanda eksplisit yang menunjuk ke pesan sebelumnya. Tool call ID,
arguments, definisi tool, kode unik, system prompt, dan pesan lain tidak dipotong.
Ini opt-in karena model harus memahami referensi ke salinan pertama; bila
akurasi menurun, kembali ke base URL biasa `/v1`. Tidak ada penyimpanan hasil
lintas request/user, panggilan summarization tambahan atau dependency baru.
Tidak semua payload memiliki duplikasi; penghematan dapat nol.

## Cline: kurangi history dari sumber

- Gunakan New Task untuk tujuan yang terpisah, bukan melanjutkan task lama
  yang tidak terkait.
- Gunakan context window yang sesuai batas gateway, bukan hanya kapasitas
  model upstream. Dengan default API_MAX_INPUT_TOKENS=16384 dan
  API_MAX_OUTPUT_TOKENS=4096, coba client context window 16384 total token
  dan max output 4096 (atau lebih rendah bila model memiliki batas lebih kecil).
  Ini saran awal konservatif, bukan batas akurat atau jaminan auto-compaction.
  Sesuaikan dengan pengaturan server/model yang sebenarnya.
- Saat tersedia, gunakan Auto-Compact, namun compaction client dapat
  mengonsumsi satu panggilan model tambahan atau kehilangan konteks lama.
- Beri scope file/command yang jelas, batasi output terminal menjadi bagian
  yang diperlukan, dan nonaktifkan MCP/rules tambahan yang tidak relevan bagi
  pekerjaan. Jangan hapus tool penting hanya demi angka token.

Contoh instruksi task yang ringkas:
> Selesaikan satu tujuan ini. Baca hanya file/range yang relevan.
> Jangan ulangi pembacaan file yang sama tanpa perubahan. Jalankan tes lokal
> yang diperlukan, laporkan ringkas hasilnya. Jika konteks membesar,
> berhenti di checkpoint: goal, file yang berubah, hasil tes dan langkah berikut.

## Mengukur

Pada respons compact, periksa:
- X-Harness-Context-Mode: compact atau passthrough bila admin mematikan kompresi
- X-Harness-Context-Input-Before: estimasi input sebelum pengurangan
- X-Harness-Estimated-Input: estimasi input yang dikirim
- X-Harness-Context-Saved-Estimate: selisih estimasi lokal

Kolom `tokens_saved` di Usage merupakan estimasi untuk optimasi konteks,
bukan pemotongan tagihan provider yang sudah diverifikasi. Laporkan input
aktual provider, cached tokens, output, request count dan hasil tes fungsional
untuk fixture coding yang sama sebelum dan sesudah; jangan menyamakan
response cache atau estimated saves dengan penghematan task nyata.
History di telemetry lama berarti seluruh pesan non-system, termasuk prompt
terkini dan hasil tools. Tools berarti definisi schema, bukan jumlah eksekusi.

Pakai satu task dummy baru per profil, dengan model, scope file, konfigurasi
dan permintaan yang sama. Hentikan perbandingan jika task gagal atau meminta
langkah yang tidak perlu. Tidak perlu menambah kuota.

### Diagnosing failed API requests

The usage history and JSON export include `api_profile` (`standard`,
`compact`, or `passthrough`), `context_saved_estimate` (local estimate,
including zero for compact requests), `error_code`, `upstream_status` when
known, and `request_id`. Older records have null diagnostics, not inferred
values. Match `X-Harness-Request-ID` to a sanitized API log entry if needed;
SSE errors carry the same ID and a stable error code. A streaming HTTP 200
alone does not establish success.

A definite pre-connect failure (connection/pool timeout, connection error,
or public-network policy rejection) contributes zero provider tokens if
no usage or output was observed. An explicit upstream rejection is also
zero under that condition. Mid-stream/read/write failures and unknown
upstream failures retain conservative estimates when reported usage is
missing; reported tokens are preserved even when the response fails.
No automatic retries are added for ambiguous failures. Incomplete streams
must not be cached as complete answers.

For fair A/B testing, restore **and save** the identical initial project
before both fresh tasks. Compare the sum of reported/mixed/estimated
usage separately, count failed requests, and validate the code outcome.
A zero compact estimate means no qualifying duplicate was removed.

### Brief retry guard for in-stream errors

If a provider sends an HTTP-200 error envelope, the gateway holds an identical
request for four seconds by default (`API_ERROR_RETRY_COOLDOWN_SEC=4`, set to
`0` to disable; capped at 60 seconds). The account, model configuration, API
profile and request payload are scoped together. Only an in-memory digest and
expiry are kept (at most 1,024 entries per worker). Different tasks, tools,
model configurations or accounts are unaffected. Downstream streaming vs
JSON framing does not bypass the guard since both use upstream streaming.

A blocked attempt gets HTTP 429, `Retry-After`, and
`X-Harness-Error-Code: retry_cooldown`. It contacts no provider and records
a `retry_blocked` usage row with zero input/output tokens; it does not extend
the cooldown. The original failed request keeps its reported or estimated
usage. No provider retry or fallback is performed automatically. Clients
that ignore Retry-After may show an error until the short cooldown ends:
wait and retry once rather than repeatedly raising quotas.

Structured error codes/types from a provider's stream are mapped to a fixed
set of safe diagnostic categories (e.g. rate limit, quota, overload,
invalid request); unknown or free-text errors retain
`upstream_stream_error`. The transport status remains HTTP 200, and no
arbitrary vendor message, prompt, or credential is written to the diagnostic
log. This is protection against rapid repeated failures, not a fix for
provider availability or a guarantee of token savings.

### Estimated USD budget before inference

The admin's per-user daily USD limit is optional (`0` keeps token-only
admission). Both `/v1` profiles check a positive USD limit **before** contacting
an upstream provider, after direct response-cache lookup and token/context
limits. Configure positive input and output prices in USD per million tokens
for each model; zero input/output rates are ambiguous (unset or genuinely
free). With a USD limit enabled, missing rates reject the request rather than
assuming it is free. For free/local or otherwise unpriced models, use the
existing token quota without a USD limit. No rates are fetched or guessed.

The projection uses estimated input + configured context margin, the final
allowed output tokens, and the greater of normal and cached input rates (no
assumed cache discount). It is compared to the remaining recorded daily
estimate. Cache hits remain zero provider cost. The API rejects requests
whose projection exceeds the budget instead of silently reducing the output
further. A cache-miss response includes `X-Harness-Pricing-Status` and, for
configured prices, `X-Harness-Estimated-Cost-USD`. Rejected requests record
zero tokens/cost and safe error codes (`budget_exhausted`,
`budget_price_unconfigured`, `budget_estimate_exceeded`), before any upstream
call. No new retry or fallback.

This is a preflight **estimate**, not a provider billing guarantee: tokenizer
counts, reasoning/billing conventions and provider prices can differ. The
actual reported or conservatively estimated usage is still recorded using
configured rates; reconcile with provider invoices. Historical zero-cost rows
are not retroactively repriced. Usage shows the token count in rows with zero
recorded cost, which does not prove free inference. Web chat retains its
existing accumulated-spend limit; the projected request guard covers the
OpenAI-compatible API only. The existing concurrency protection is per worker;
keep one API worker for a small VPS/PaaS.

### Tool-call diagnostics

Tool calls are assembled from upstream fragments before they are returned to a
client. A complete call must have a unique ID, an available function name, and
arguments that parse as a JSON object. The original argument string is kept
unchanged and AI Guard remains fail-closed. The API records a fixed diagnostic:
`tool_call_incomplete`, `tool_call_duplicate_id`, `tool_call_unavailable`,
`tool_call_guard_blocked`, `tool_call_invalid_json`, or
`tool_call_invalid_object`. Older records may still show `invalid_tool_call`.
Rejected calls are not emitted or repaired, and their reported provider token
usage is retained. No automatic retry, model fallback, or provider call is
added. Diagnostic logs do not include argument values, tool names, or IDs.


## Offline coding benchmark (no provider key)

Run the following from `apps/api` with Python 3.12 or later (no extra
dependencies or provider credentials required for the CLI):

```powershell
python -m app.evals.compact_benchmark
python -m app.evals.compact_benchmark --json
```

This replays identical **synthetic** coding conversation prefixes under the
standard and compact transformations. Each profile gets the same request
count, system prompt, tool schemas and task context. Each row sums the local
input estimate over all requests; JSON also includes each request, peak input
and unchanged system/tool-schema estimates. Scenarios cover small unique
tasks, repeated workspace metadata, repeated read-only results, mixed changed
content and repeated mutating tools or different read arguments. Zero savings
are expected where no eligible duplicate exists. Structural checks verify the
original references, preserved tool IDs/arguments and unique/dynamic content,
and append-only compact prefixes.

The API regression test uses an in-process fixture provider and compares the
CLI's measurements with real `/v1` and `/v1/compact` headers (both JSON and
streaming responses). Run it with the existing API dev dependencies:

```powershell
python -m pytest -q tests/test_compact_benchmark.py
```

No production calls, real files, keys or provider output are collected. The
reported values are **local estimates** for synthetic fixtures, not provider
billing, model comprehension, or a real Cline task comparison. Do not use
the percentages as a universal performance claim. This benchmark is dev/CI
only; it adds no endpoint, service or background workload.


## Reading the Usage dashboard

The quota window is the server's UTC day (00:00 UTC to the next 00:00 UTC;
07:00 WIB for Jakarta). Refresh manually after the reset; no background
polling. Recent history contains the latest 30 recorded rows across days,
with UTC timestamps. The daily API profile summary aggregates **all** recorded
rows for the signed-in account, even when history is truncated. Standard,
Compact, Passthrough and unknown/legacy profiles remain distinct; web usage is
included in the quota but not the API profile table.

Outcome tokens are the recorded input plus output for each status, including
errors with reported or estimated usage even on upstream HTTP 200. A local
budget rejection, an upstream HTTP rejection, an ambiguous rejection and a
retry cooldown are distinguished only from recorded evidence. Some early
rejections do not produce a usage row, so this is not an access log or count
of provider calls. Zero recorded tokens do not prove zero provider charges.
Mixed provenance means partial provider reporting; it is not possible to split
those row totals into exact reported and estimated subtotals.

Provider cached input is already included in input tokens. Cache-hit saved
estimates and local compact estimates are shown separately (not additive);
compact estimates on non-successful attempts may include local preflight
blocks. They are not provider-billed savings. Costs use configured model
prices. The account download includes personal messages and file metadata as
well as usage; for incident diagnosis, use only the affected recent row.
This is a read-only dashboard change with no new logs, migration or AI calls.
