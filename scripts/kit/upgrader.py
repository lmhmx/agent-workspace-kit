#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向后兼容薄垫片：委托 `awkit.upgrader`。"""
from __future__ import annotations

import sys

from awkit import upgrader as _target

for _k, _v in vars(_target).items():
    if not (_k.startswith("__") and _k.endswith("__")):
        globals()[_k] = _v

if __name__ != "__main__" and __name__ in sys.modules:
    sys.modules[__name__] = _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
