#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板全量纯标准库回归测试聚合入口（向后兼容 `python tests/test_template.py -v`）。

拆分后的领域测试模块：
- tests/test_governance.py
- tests/test_plugins.py
- tests/test_report_cn.py
- tests/test_project_lifecycle.py
"""
from __future__ import annotations

import fnmatch
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

TEST_MODULES = (
    "test_governance",
    "test_plugins",
    "test_report_cn",
    "test_project_lifecycle",
)


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    # 通过 `python -m unittest discover -s tests -p "test_*.py"` 运行时，各子模块已被直接发现，避免重复执行
    if pattern is not None and any(fnmatch.fnmatch(f"{m}.py", pattern) for m in TEST_MODULES):
        return unittest.TestSuite()
    suite = unittest.TestSuite()
    for mod_name in TEST_MODULES:
        suite.addTests(loader.loadTestsFromName(mod_name))
    return suite


if __name__ == "__main__":
    unittest.main()
