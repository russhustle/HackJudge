"""Best-effort filtering for common credential formats."""

import re

SECRET_CONTENT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"\b(?:gh[pousr]_[a-zA-Z0-9_]{20,}|github_pat_[a-zA-Z0-9_]{20,}|"
    r"xox[baprs]-[a-zA-Z0-9-]{10,}|(?:sk|rk)_live_[a-zA-Z0-9]{10,}|AIza[a-zA-Z0-9_-]{30,})\b|"
    r"https?://[^/\s:@]+:[^/\s@]+@|"
    r"""(?ix:(?:password|passwd|secret(?:[_-]?access)?[_-]?key|(?:api|access|auth|refresh)[_-]?(?:key|token)|client[_-]?secret)
    ["']?\s*[:=]\s*["'][^"'\r\n]{8,}["'])""",
)


def redact(value: str) -> str:
    return "[omitted: potential credential]" if SECRET_CONTENT.search(value) else value


def has_secret(value: object) -> bool:
    if isinstance(value, str):
        return bool(SECRET_CONTENT.search(value))
    if isinstance(value, dict):
        return any(has_secret(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_secret(item) for item in value)
    return False
