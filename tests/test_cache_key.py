#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for portable shared cache key generation and CLI cache-dir."""

import sys
import unittest
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from procodewave.git_ops import (
    normalize_origin_url,
)


class TestCacheKeyAndCli(unittest.TestCase):
    def test_normalize_origin_url_equivalence_and_secret_strip(self):
        urls = [
            "https://github.com/acme/widget.git",
            "https://oauth2:glpat-SECRET123@github.com/acme/widget.git/",
            "http://user:pass@github.com:8080/acme/widget",
            "git@github.com:acme/widget.git",
            "ssh://git@github.com/acme/widget.git",
        ]
        normalized = [normalize_origin_url(u) for u in urls]
        for n in normalized:
            self.assertEqual(n, "github.com/acme/widget")
            self.assertNotIn("SECRET123", n)
            self.assertNotIn("oauth2", n)


if __name__ == "__main__":
    unittest.main()
