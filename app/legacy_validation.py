"""Compatibility runner for the former exploration validation command."""

from __future__ import annotations

from scripts.run_tests import main as run_formal_tests


def run_validation() -> None:
    """Run the formal suite while preserving the old command entry point."""
    result = run_formal_tests()
    if result:
        raise SystemExit(result)
    print("PASS: formal V0 model tests completed (no network calls, no external credentials).")
