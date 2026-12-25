"""Short code generation and custom alias validation."""

import re
import secrets

# Base58-style alphabet: no 0/O or 1/l/I, so codes survive being read aloud or printed.
ALPHABET = "23456789abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"

ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,31}$")

RESERVED = frozenset(
    {
        "admin",
        "api",
        "dashboard",
        "docs",
        "favicon.ico",
        "health",
        "login",
        "logout",
        "openapi.json",
        "redoc",
        "robots.txt",
        "static",
    }
)


def is_code(text: str) -> bool:
    """Whether this could be a short code at all. Anything else never reaches the database."""
    return ALIAS_RE.fullmatch(text) is not None


def generate_code(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def validate_alias(alias: str) -> str:
    if not ALIAS_RE.fullmatch(alias):
        raise ValueError(
            "Alias must be 3-32 characters: letters, digits, '-' or '_', starting with a letter or digit."
        )
    if alias.lower() in RESERVED:
        raise ValueError(f"'{alias}' is reserved.")
    return alias
