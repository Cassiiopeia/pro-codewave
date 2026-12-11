#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Module entrypoint for `python -m diffguard`."""

import sys
from diffguard.cli import main

if __name__ == "__main__":
    sys.exit(main())
