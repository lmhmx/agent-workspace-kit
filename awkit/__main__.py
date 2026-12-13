#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""支持 `python -m awkit ...` 直接运行统一 CLI。"""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
