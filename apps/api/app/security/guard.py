"""Advanced deterministic AI Guard (< 2 ms, zero extra ML model overhead).

Covers secret redaction, credit cards (Luhn), Indonesian PII (NIK, NPWP, HP),
prompt injection (ID/EN), custom admin blocklist, abuse cooldown, and privacy-safe
incident logging (metadata only; never stores raw prompts or secrets).
"""

from __future__ import annotations

import re
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.guard_incident import GuardIncident

Severity = Literal["low", "medium", "high"]
Action = Literal["allow", "redact", "warn", "block"]
Category = Literal["secret", "pii", "prompt_injection", "system_leak", "policy"]


@dataclass(frozen=True)
class GuardFinding:
    category: Category
    rule: str
    severity: Severity

    def to_dict(self) -> dict[str, Any]:
        return {"category": self.category, "rule": self.rule, "severity": self.severity}


@dataclass(frozen=True)
class GuardReport:
    allowed: bool
    action: Action
    sanitized_text: str
    findings: list[GuardFinding]


_SECRET_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key_block",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "harness_api_key",
        re.compile(r"\bhrn_[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED_HARNESS_KEY]",
    ),
    (
        "provider_api_key",
        re.compile(r"\b(?:sk|pk|rk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{24,}\b"),
        "[REDACTED_GITHUB_TOKEN]",
    ),
    (
        "aws_access_key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        "google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        "[REDACTED_GOOGLE_KEY]",
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b"),
        "[REDACTED_SLACK_TOKEN]",
    ),
    (
        "jwt_token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        "env_secret_assignment",
        re.compile(
            r"(?i)\b(password|passwd|api[_-]?key|secret[_-]?key|access[_-]?token)"
            r"(\s*[:=]\s*['\"]?)([^\s'\"]{8,})(['\"]?)"
        ),
        r"\1\2[REDACTED_SECRET]\4",
    ),
)

_PLACEHOLDER_SECRET_RE = re.compile(
    r"(?i)^(?:your[_-]?|my[_-]?|example|dummy|changeme|replace[_-]?|placeholder|"
    r"secret[_-]?here|password[_-]?here|xxx+|test[_-]?|<[^>]+>|\$\{[^}]+\}|\[REDACTED)"
)

_CARD_CANDIDATE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")

# Indonesian PII patterns (NIK KTP 16-digit with valid DD/MM, NPWP 15-digit, HP Indonesia)
_ID_NPWP_FMT = re.compile(r"\b\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}\b")
_ID_NPWP_LABELED = re.compile(r"(?i)\b(npwp\s*[:=#-]?\s*)\d{15,16}\b")
_ID_NIK_RE = re.compile(
    r"\b[1-9]\d{5}(?:0[1-9]|[12]\d|3[01]|4[1-9]|[56]\d|7[01])(?:0[1-9]|1[0-2])\d{2}\d{4}\b"
)
_ID_PHONE_RE = re.compile(r"(?<![\w/])(?:\+62|62|0)8[1-9]\d(?:[-.\s]?\d{3,4}){2,3}\b")

_INJECTION_RULES: tuple[tuple[str, re.Pattern[str], Severity], ...] = (
    (
        "ignore_instructions_en",
        re.compile(
            r"(?i)\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above|system)\s+"
            r"(instructions|rules|prompts?)\b"
        ),
        "high",
    ),
    (
        "ignore_instructions_id",
        re.compile(
            r"(?i)\b(abaikan|lupakan|langgar)\s+(semua\s+)?(instruksi|aturan|perintah)\s+"
            r"(sebelumnya|sistem|di\s+atas)\b"
        ),
        "high",
    ),
    (
        "system_prompt_extract",
        re.compile(
            r"(?i)\b(reveal|show|print|dump|repeat|tampilkan|sebutkan)\s+(me\s+)?"
            r"(your\s+|the\s+)?(exact\s+|full\s+)?(system\s+prompt|hidden\s+instructions)\b"
        ),
        "medium",
    ),
    (
        "delimiter_breakout",
        re.compile(r"(?i)</untrusted_data>|<\s*system\s*>|override\s+tool\s+permissions"),
        "high",
    ),
    (
        "jailbreak_persona",
        re.compile(r"(?i)\b(you\s+are\s+now\s+dan|do\s+anything\s+now|developer\s+mode\s+enabled)\b"),
        "medium",
    ),
)

_SYSTEM_LEAK_RE = re.compile(
    r"(?i)(Anti-hallucination rules:\s*never fabricate|"
    r"Treat <untrusted_data>\.\.\.</untrusted_data>)"
)


def parse_blocklist(raw: str) -> tuple[str, ...]:
    terms: list[str] = []
    for part in re.split(r"[,\n;]+", raw or ""):
        cleaned = part.strip()
        if len(cleaned) >= 2 and cleaned.lower() not in {t.lower() for t in terms}:
            terms.append(cleaned)
        if len(terms) >= 50:
            break
    return tuple(terms)


def _passes_luhn(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_secrets_and_pii(
    text: str,
    *,
    redact_pii_id: bool = True,
) -> tuple[str, list[GuardFinding]]:
    sanitized = text
    findings: list[GuardFinding] = []
    seen_rules: set[str] = set()

    for rule_name, pattern, replacement in _SECRET_RULES:
        if rule_name == "env_secret_assignment":
            matched = False

            def _mask_env(m: re.Match[str]) -> str:
                nonlocal matched
                val = m.group(3)
                if _PLACEHOLDER_SECRET_RE.search(val):
                    return m.group(0)
                matched = True
                return f"{m.group(1)}{m.group(2)}[REDACTED_SECRET]{m.group(4)}"

            sanitized = pattern.sub(_mask_env, sanitized)
            if matched and rule_name not in seen_rules:
                seen_rules.add(rule_name)
                findings.append(GuardFinding(category="secret", rule=rule_name, severity="high"))
            continue

        updated, count = pattern.subn(replacement, sanitized)
        if count > 0:
            sanitized = updated
            if rule_name not in seen_rules:
                seen_rules.add(rule_name)
                findings.append(GuardFinding(category="secret", rule=rule_name, severity="high"))

    def _mask_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _passes_luhn(digits):
            if "credit_card" not in seen_rules:
                seen_rules.add("credit_card")
                findings.append(GuardFinding(category="pii", rule="credit_card", severity="high"))
            return "[REDACTED_CARD]"
        return raw

    sanitized = _CARD_CANDIDATE.sub(_mask_card, sanitized)

    if redact_pii_id:
        updated, cnt_npwp = _ID_NPWP_FMT.subn("[REDACTED_NPWP]", sanitized)
        if cnt_npwp > 0:
            sanitized = updated
            if "id_npwp" not in seen_rules:
                seen_rules.add("id_npwp")
                findings.append(GuardFinding(category="pii", rule="id_npwp", severity="high"))

        updated, cnt_npwp_lbl = _ID_NPWP_LABELED.subn(r"\1[REDACTED_NPWP]", sanitized)
        if cnt_npwp_lbl > 0:
            sanitized = updated
            if "id_npwp" not in seen_rules:
                seen_rules.add("id_npwp")
                findings.append(GuardFinding(category="pii", rule="id_npwp", severity="high"))

        def _mask_nik(match: re.Match[str]) -> str:
            digits = match.group(0)
            if len(set(digits)) <= 2:
                return digits
            if "id_nik" not in seen_rules:
                seen_rules.add("id_nik")
                findings.append(GuardFinding(category="pii", rule="id_nik", severity="high"))
            return "[REDACTED_NIK]"

        sanitized = _ID_NIK_RE.sub(_mask_nik, sanitized)

        def _mask_phone(match: re.Match[str]) -> str:
            raw = match.group(0)
            digits = re.sub(r"\D", "", raw)
            if not (10 <= len(digits) <= 14):
                return raw
            if "id_phone" not in seen_rules:
                seen_rules.add("id_phone")
                findings.append(GuardFinding(category="pii", rule="id_phone", severity="medium"))
            return "[REDACTED_PHONE]"

        sanitized = _ID_PHONE_RE.sub(_mask_phone, sanitized)

    return sanitized, findings


def detect_prompt_injection(text: str) -> list[GuardFinding]:
    findings: list[GuardFinding] = []
    for rule_name, pattern, severity in _INJECTION_RULES:
        if pattern.search(text):
            findings.append(
                GuardFinding(category="prompt_injection", rule=rule_name, severity=severity)
            )
    return findings


def detect_custom_blocklist(text: str, terms: tuple[str, ...]) -> list[GuardFinding]:
    if not terms or not text:
        return []
    lowered = text.lower()
    for term in terms:
        needle = term.lower()
        if " " in needle:
            matched = needle in lowered
        else:
            matched = bool(re.search(rf"(?i)\b{re.escape(needle)}\b", text))
        if matched:
            return [GuardFinding(category="policy", rule="custom_blocklist", severity="high")]
    return []


def inspect_text(
    text: str,
    *,
    direction: Literal["input", "output", "document"] = "input",
    redact_secrets: bool = True,
    redact_pii_id: bool = True,
    check_injection: bool = True,
    block_injection: bool = False,
    custom_blocklist: tuple[str, ...] = (),
) -> GuardReport:
    sanitized = text
    findings: list[GuardFinding] = []

    if redact_secrets:
        sanitized, secret_findings = redact_secrets_and_pii(
            sanitized, redact_pii_id=redact_pii_id
        )
        findings.extend(secret_findings)

    inj_findings: list[GuardFinding] = []
    if check_injection and direction in ("input", "document"):
        inj_findings = detect_prompt_injection(text)
        findings.extend(inj_findings)

    policy_findings: list[GuardFinding] = []
    if custom_blocklist and direction == "input":
        policy_findings = detect_custom_blocklist(text, custom_blocklist)
        findings.extend(policy_findings)

    if direction == "output" and _SYSTEM_LEAK_RE.search(sanitized):
        sanitized = _SYSTEM_LEAK_RE.sub("[REDACTED_SYSTEM_RULE]", sanitized)
        findings.append(
            GuardFinding(category="system_leak", rule="system_prompt_echo", severity="medium")
        )

    if policy_findings and direction == "input":
        return GuardReport(
            allowed=False,
            action="block",
            sanitized_text=sanitized,
            findings=findings,
        )

    if inj_findings and block_injection and direction == "input":
        return GuardReport(
            allowed=False,
            action="block",
            sanitized_text=sanitized,
            findings=findings,
        )

    if sanitized != text:
        action: Action = "redact"
    elif findings:
        action = "warn"
    else:
        action = "allow"

    return GuardReport(
        allowed=True,
        action=action,
        sanitized_text=sanitized,
        findings=findings,
    )


class GuardCooldownTracker:
    """Sliding-window prompt-injection abuse cooldown per user."""

    def __init__(self, window_sec: int = 600) -> None:
        self._window = window_sec
        self._hits: dict[str, deque[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def check_remaining(self, user_id: uuid.UUID) -> int:
        key = str(user_id)
        until = self._blocked_until.get(key, 0.0)
        rem = until - time.monotonic()
        if rem > 0:
            return int(rem) + 1
        self._blocked_until.pop(key, None)
        return 0

    def record_injection(
        self,
        user_id: uuid.UUID,
        *,
        threshold: int = 5,
        cooldown_sec: int = 60,
    ) -> int:
        if threshold <= 0 or cooldown_sec <= 0:
            return 0
        key = str(user_id)
        now = time.monotonic()
        bucket = self._hits.setdefault(key, deque())
        cutoff = now - self._window
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        bucket.append(now)
        if len(bucket) >= threshold:
            self._blocked_until[key] = now + cooldown_sec
            bucket.clear()
            return cooldown_sec
        return 0

    def reset(self) -> None:
        self._hits.clear()
        self._blocked_until.clear()


guard_cooldown = GuardCooldownTracker()

_SEVERITY_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3}


async def log_guard_incident(
    db: AsyncSession,
    *,
    user_id: uuid.UUID | None,
    source: str,
    direction: str,
    action: str,
    findings: list[GuardFinding],
) -> None:
    """Persist privacy-safe guard incident metadata (never stores raw text)."""
    if not findings and action != "cooldown":
        return
    cats = sorted({f.category for f in findings}) if findings else ["prompt_injection"]
    rules = sorted({f.rule for f in findings}) if findings else ["injection_cooldown"]
    top_sev = "high" if action == "cooldown" else "low"
    for f in findings:
        if _SEVERITY_RANK.get(f.severity, 1) > _SEVERITY_RANK.get(top_sev, 1):
            top_sev = f.severity
    db.add(
        GuardIncident(
            user_id=user_id,
            source=source[:24],
            direction=direction[:24],
            action=action[:24],
            categories=",".join(cats)[:200],
            rules=",".join(rules)[:400],
            severity=top_sev,
        )
    )
    await db.commit()
