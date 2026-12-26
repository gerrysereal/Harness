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
