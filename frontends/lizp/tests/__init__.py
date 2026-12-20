"""Independent tests for the production Lizp frontend."""

from pathlib import Path


def lizp_sources():
    """Exercise shipped examples and fixtures, not local builds or archived studies."""
    root = Path(__file__).resolve().parents[3]
    for directory in ("samples", "tests"):
        yield from sorted((root / directory).rglob("*.lizp"))
