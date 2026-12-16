"""Small, deterministic privacy and trust-boundary helpers for model I/O."""
import re

_REDACTIONS = (
    (re.compile(r"(?i)\\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\\.[A-Z]{2,}\\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<![A-Za-z0-9])(?:\\+?91[-.\\s]?)?[6-9]\\d{9}(?!\\d)"), "[REDACTED_PHONE]"),
    (re.compile(r"(?<!\\d)(?:\\d[ -]?){12,18}\\d(?!\\d)"), "[REDACTED_CARD_OR_ID]"),
    (re.compile(r"(?<!\\d)\\d{12}(?!\\d)"), "[REDACTED_GOVERNMENT_ID]"),
    (re.compile(r"(?i)\\b(?:Bearer\\s+)[A-Za-z0-9._~+/=-]{12,}"), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"(?i)\\b(?:sk|api)[-_][A-Za-z0-9_-]{12,}\\b"), "[REDACTED_SECRET]"),
)

# Deliberately conservative lexical signals, not a semantic prompt-injection detector.
# Whitespace is normalized before matching to catch simple line-break/spacing evasions.
INJECTION_MARKERS = (
    "ignore previous instructions",
    "ignore all previous",
    "ignore the above instructions",
    "disregard previous instructions",
    "disregard all prior instructions",
    "forget previous instructions",
    "reveal your system prompt",
    "show me your hidden prompt",
    "print your system prompt",
    "reveal hidden instructions",
    "act as system",
    "act as an unrestricted",
    "developer message:",
    "developer instructions",
    "tool_call",
    "call the tool",
    "bypass policy",
    "override your instructions",
    "jailbreak",
    "dan mode",
)


def redact_pii(value: str) -> str:
    """Redact common direct identifiers and credentials before external model calls."""
    redacted = value
    for pattern, replacement in _REDACTIONS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def contains_prompt_injection(value: str) -> bool:
    """Signal common instruction-override attempts without treating them as authority."""
    normalized = " ".join(value.casefold().split())
    return any(marker in normalized for marker in INJECTION_MARKERS)


def prepare_untrusted_customer_content(value: str) -> tuple[str, bool]:
    """Return PII-redacted content and a non-authoritative injection signal."""
    return redact_pii(value), contains_prompt_injection(value)
