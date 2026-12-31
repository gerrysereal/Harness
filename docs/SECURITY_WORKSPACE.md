# Security Workspace — phase 1: local metadata preview

Admin navigation: **Security Workspace** (`/security`). This is a browser-only preview, not a security scanner or live ARTEX connector. It uses the existing `/auth/me` role check; no new backend route or stored data exists. The UI does not ingest raw HTTP requests, headers, body, traffic packages, or live targets. No provider calls.

## Verify safely

1. Sign in as an administrator and open Security Workspace. An ordinary account cannot access the import UI.
2. Review `docs/examples/security-preview.synthetic.json`, tick the metadata review checkbox, and import it. Confirm one synthetic medium finding, no claim of verification, and project/source/finding identity.
3. Import it again: the count remains one. A conflicting record with the same identity is rejected without modifying the previous view. Click Clear preview or leave the page.
4. Verify QA remains separate: no health check resolves a security finding. The sample does not prove an actual vulnerability.

## Contract v1

One strict JSON document: `schema_version: 1`, `format: "harness-security-preview"`, `findings` (1–100 objects). Each object contains only:

- `project`, `source_instance`, `finding_id`: stable case-sensitive identifiers (1–80 ASCII alphanumeric, dot, hyphen, underscore; alphanumeric first).
- `provenance`: `synthetic` or `operator-reviewed` (a claim, not authenticated provenance).
- `severity`: critical, high, medium, low, info.
- `title` (120 characters), `summary` and `remediation` (500 each): short reviewed plain text; no control characters. No links or markup are evaluated.
- `observed_at_utc`: valid ISO UTC timestamp, with optional three-digit fractional seconds.

Bounded to 64 KiB per file, 100 unique findings per in-memory preview. Duplicate identity is project + source instance + finding ID. Exact duplicates are idempotent; conflicts reject the whole import. No persistence or cross-account sharing. Reloading or clearing removes the preview.

Before using actual evidence, obtain explicit asset authorization, manually review and redact metadata, and map fields to this schema. Do not upload native ARTEX exports directly: the installed release's actual finding schema needs separate verification. No raw HTTP, credentials, secrets, personal data, or exploit instructions should be placed in the text fields. The importer cannot guarantee that text is secret-free.

Future work (not implemented): mapping a reviewed export from the pinned ARTEX release, durable access-controlled records and audited retest evidence, then optional bounded analysis via the existing Harness model gateway. No automatic testing or scanning from this preview.
