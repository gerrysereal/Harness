# Harness Security Review Checklist

| Control | Implementation |
| --- | --- |
| Argon2id passwords | `app/security/passwords.py` (`argon2.Type.ID`) |
| HttpOnly Secure SameSite cookies | `app/security/cookies.py` (`httponly=True`, `samesite="lax"`, `secure=True` outside dev) |
| CSRF protection | Per-session CSRF token checked via `secrets.compare_digest` in `require_csrf` / `require_admin_csrf` |
| Strict CORS & security headers | Allowlist from `CORS_ORIGINS` (`*` rejected outside dev); `nosniff`, `DENY`, `Referrer-Policy`, `Permissions-Policy`, `CSP`, `HSTS` |
| Rate-limited auth & capacity | Sliding-window limiter on `/auth/*` and per-user RPM + daily token quota on web chat & `/v1/*` |
| Anti-IDOR & RBAC | Every query scoped by `user_id`; `/admin/*` enforces `role == "admin"` + CSRF |
| Safe uploads | Allowlist extensions, streaming size cap, random server-side names outside web root, isolated subprocess text extraction with timeout |
| Untrusted data isolation | File and web outputs wrapped in `<untrusted_data>` delimiters with closing-tag escaping |
| Read-only & SSRF-safe tools | Core tools read-only and user-scoped; optional tools disabled by default; web fetch/search block private/loopback/link-local IPs & unsafe redirects |
| Secrets & privacy | Secrets only in env (enforced at startup outside dev); model API keys Fernet-encrypted; user API keys SHA-256 hashed; no prompt/key logging; export & delete account supported |
