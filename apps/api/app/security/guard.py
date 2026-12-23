"""Lightweight, deterministic AI Guard (< 2 ms, zero extra ML model overhead)."""

import re
from dataclasses import dataclass
from typing import Any, Literal

Severity = Literal["low", "medium", "high"]
Action = Literal["allow", "redact", "warn", "block"]


@dataclass(frozen=True)
class GuardFinding:
    category: Literal["secret", "pii", "prompt_injection", "system_leak"]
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


def redact_secrets_and_pii(text: str) -> tuple[str, list[GuardFinding]]:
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
    return sanitized, findings


def detect_prompt_injection(text: str) -> list[GuardFinding]:
    findings: list[GuardFinding] = []
    for rule_name, pattern, severity in _INJECTION_RULES:
        if pattern.search(text):
            findings.append(
                GuardFinding(category="prompt_injection", rule=rule_name, severity=severity)
            )
    return findings


def inspect_text(
    text: str,
    *,
    direction: Literal["input", "output", "document"] = "input",
    redact_secrets: bool = True,
    check_injection: bool = True,
    block_injection: bool = False,
) -> GuardReport:
    sanitized = text
    findings: list[GuardFinding] = []

    if redact_secrets:
        sanitized, secret_findings = redact_secrets_and_pii(sanitized)
        findings.extend(secret_findings)

    inj_findings: list[GuardFinding] = []
    if check_injection and direction in ("input", "document"):
        inj_findings = detect_prompt_injection(text)
        findings.extend(inj_findings)

    if direction == "output" and _SYSTEM_LEAK_RE.search(sanitized):
        sanitized = _SYSTEM_LEAK_RE.sub("[REDACTED_SYSTEM_RULE]", sanitized)
        findings.append(
            GuardFinding(category="system_leak", rule="system_prompt_echo", severity="medium")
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
