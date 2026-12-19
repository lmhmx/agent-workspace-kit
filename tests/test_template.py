#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板全量纯标准库回归测试聚合入口（兼容 `python tests/test_template.py -v [-j auto|N]`）。

拆分后的领域测试模块：
- tests/test_governance.py
- tests/test_plugins.py
- tests/test_report_cn.py
- tests/test_project_lifecycle.py
"""
from __future__ import annotations

import concurrent.futures
import fnmatch
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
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


def _collect_test_ids(suite: unittest.TestSuite) -> list[str]:
    out: list[str] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            out.extend(_collect_test_ids(item))
        else:
            out.append(item.id())
    return out


def _run_parallel(jobs: int, remaining_args: list[str]) -> int:
    loader = unittest.TestLoader()
    target_names = [a for a in remaining_args if not a.startswith("-")]
    suite = unittest.TestSuite()
    if target_names:
        for name in target_names:
            suite.addTests(loader.loadTestsFromName(name))
    else:
        for mod_name in TEST_MODULES:
            suite.addTests(loader.loadTestsFromName(mod_name))

    test_ids = _collect_test_ids(suite)
    if not test_ids:
        print("Ran 0 tests in 0.000s\n\nOK")
        return 0

    def _exec_one(tid: str) -> tuple[str, int, float, str]:
        t0 = time.perf_counter()
        qual = tid if tid.startswith("tests.") else f"tests.{tid}"
        res = subprocess.run(
            [sys.executable, "-m", "unittest", qual],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return tid, res.returncode, time.perf_counter() - t0, (res.stdout + res.stderr)

    t_start = time.perf_counter()
    failures: list[tuple[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futs = {pool.submit(_exec_one, tid): tid for tid in test_ids}
        for fut in concurrent.futures.as_completed(futs):
            tid, rc, dt, out = fut.result()
            status = "ok" if rc == 0 else "FAIL"
            print(f"{tid} ... {status} ({dt:.2f}s)", file=sys.stderr, flush=True)
            if rc != 0:
                failures.append((tid, out))

    elapsed = time.perf_counter() - t_start
    for tid, out in failures:
        print("=" * 70, file=sys.stderr)
        print(f"FAIL: {tid}", file=sys.stderr)
        print(out, file=sys.stderr)
    print("-" * 70, file=sys.stderr)
    print(f"Ran {len(test_ids)} tests in {elapsed:.3f}s (jobs={jobs})\n", file=sys.stderr)
    if failures:
        print(f"FAILED (failures={len(failures)})", file=sys.stderr)
        return 1
    print("OK", file=sys.stderr)
    return 0


def _extract_jobs_arg(argv: list[str]) -> tuple[int | None, list[str]]:
    raw_jobs: str | None = os.environ.get("AWKIT_TEST_JOBS", "").strip() or None
    cleaned: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-j", "--jobs"):
            if i + 1 >= len(argv):
                raise ValueError(f"{tok} 需要参数（正整数或 auto）")
            raw_jobs = argv[i + 1].strip()
            i += 2
            continue
        if tok.startswith("--jobs="):
            raw_jobs = tok.split("=", 1)[1].strip()
            i += 1
            continue
        if tok.startswith("-j") and len(tok) > 2 and (tok[2:].isdigit() or tok[2:] == "auto"):
            raw_jobs = tok[2:]
            i += 1
            continue
        cleaned.append(tok)
        i += 1
    if not raw_jobs:
        return None, cleaned
    if raw_jobs.lower() == "auto":
        return min(8, max(2, os.cpu_count() or 4)), cleaned
    val = int(raw_jobs)
    return (val if val > 1 else None), cleaned


if __name__ == "__main__":
    jobs_val, rest_argv = _extract_jobs_arg(sys.argv[1:])
    if jobs_val is not None:
        raise SystemExit(_run_parallel(jobs_val, rest_argv))
    unittest.main(argv=[sys.argv[0], *rest_argv])
