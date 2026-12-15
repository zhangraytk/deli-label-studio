"""Run discovered tests from any directory; opt out of Tk with DELI_SKIP_TK_TESTS=1.

Use --pattern test_canvas.py for a targeted run. Swift tests remain enabled by
default; DELI_SKIP_SWIFT_TESTS is handled by their own test decorators.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-p", "--pattern", default="test_*.py", help="test filename glob")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    tests = ROOT / "tests"
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    # Filter filenames before discovery imports modules, so Tk is never required
    # by the non-GUI job. New test_*.py files are picked up automatically.
    for path in sorted(tests.glob(args.pattern)):
        if not path.is_file():
            continue
        if os.environ.get("DELI_SKIP_TK_TESTS") == "1" and path.name == "test_gui.py":
            continue
        suite.addTests(loader.discover(str(tests), pattern=path.name))
    if suite.countTestCases() == 0:
        print("No tests discovered for the selected pattern/environment.", file=sys.stderr)
        return 2
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
