#!/usr/bin/env python3
"""Cairo test runner — discovers and runs all test_*.py modules."""

import sys
import unittest
from pathlib import Path

TEST_DIR = Path(__file__).parent
sys.path.insert(0, str(TEST_DIR.parent.parent))


def load_tests(loader: unittest.TestLoader, standard_tests, pattern):
    """Custom loader to use unittest discovery with our pattern."""
    return loader.discover(start_dir=str(TEST_DIR), pattern="test_*.py")


if __name__ == "__main__":
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(TEST_DIR), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2, failfast=False)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)