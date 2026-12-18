"""Keeping secrets out of every output (condition C5 of the engine lab).

The only secret the harness holds is the read-only S3 key. Anything that can reach a log, a JSON line or an exception
message goes through `scrub`, which replaces every registered secret value by `***`.
"""

from __future__ import annotations

_SECRETS: set[str] = set()


def register(*values: str) -> None:
    """Remember secret values (values shorter than 4 characters are ignored: they would match everywhere)."""
    _SECRETS.update(v for v in values if v and len(v) >= 4)


def scrub(text: str) -> str:
    """`text` with every registered secret replaced by `***`."""
    for secret in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def describe_error(exc: BaseException, limit: int = 600) -> str:
    """`ExceptionType: message`, scrubbed and cut to `limit` characters (one line)."""
    text = scrub(f"{type(exc).__name__}: {exc}")
    return " ".join(text.split())[:limit]
