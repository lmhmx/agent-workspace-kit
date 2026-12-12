#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向后兼容薄垫片：委托执行 scripts.kit.creator（或使用 `awkit init`）。"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.kit import creator as _creator  # noqa: E402

for _k, _v in vars(_creator).items():
    if not (_k.startswith("__") and _k.endswith("__")):
        globals()[_k] = _v

if __name__ != "__main__" and __name__ in sys.modules:
    sys.modules[__name__] = _creator

if __name__ == "__main__":
    raise SystemExit(_creator.main())
