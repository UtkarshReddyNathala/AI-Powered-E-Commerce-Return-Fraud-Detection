"""Shared helpers for the check scripts: service addresses, database queries,
and the Check class that prints PASS / FAIL.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
import psycopg

# Model output (Critic vetoes, explanations) can contain curly quotes and long dashes
# that the Windows console (cp1252) cannot show; replace them instead of crashing.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _dotenv() -> dict[str, str]:
    """Read the values from the project's .env file."""
    f = Path(__file__).resolve().parents[1] / ".env"
    out: dict[str, str] = {}
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


_E = _dotenv()
_PW = _E.get("POSTGRES_PASSWORD", "")
_USER = _E.get("POSTGRES_USER", "returnguard")
_DB = _E.get("POSTGRES_DB", "returnguard")

API = os.getenv("RG_API", "http://localhost:8000")
PG = os.getenv("RG_PG_DSN", f"postgresql://{_USER}:{_PW}@localhost:5432/{_DB}")
KEYCLOAK = os.getenv("RG_KEYCLOAK", "http://localhost:8081")
MINIO = os.getenv("RG_MINIO", "http://localhost:9000")
LANGFUSE = os.getenv("RG_LANGFUSE", "http://localhost:3001")
BIFROST = os.getenv("RG_BIFROST", "http://localhost:8090")


def run(cmd: list[str]):
    """Run a command with UTF-8 output (the Windows console uses cp1252 by default)."""
    import subprocess

    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def db() -> psycopg.Connection:
    """Open a connection to the app database."""
    return psycopg.connect(PG, autocommit=True)


def q1(sql: str, **params):
    """Run a query and return the first value."""
    with db() as c:
        row = c.execute(sql, params).fetchone()
        return row[0] if row and len(row) == 1 else row


def qall(sql: str, **params):
    """Run a query and return every row."""
    with db() as c:
        return c.execute(sql, params).fetchall()


class Check:
    """Collects pass/fail results for one check script."""

    def __init__(self, name: str):
        """Start a new check with a name."""
        self.name = name
        self.failed = 0

    def ok(self, cond: bool, msg: str) -> None:
        """Record one result and print PASS or FAIL."""
        mark = "PASS" if cond else "FAIL"
        if not cond:
            self.failed += 1
        print(f"  [{mark}] {msg}")

    def done(self) -> None:
        """Print the summary and exit with 0 (all passed) or 1."""
        if self.failed:
            print(f"\n{self.name}: {self.failed} check(s) FAILED\n")
            sys.exit(1)
        print(f"\n{self.name}: all checks passed\n")


__all__ = [
    "API",
    "KEYCLOAK",
    "MINIO",
    "LANGFUSE",
    "BIFROST",
    "db",
    "q1",
    "qall",
    "run",
    "Check",
    "httpx",
]
