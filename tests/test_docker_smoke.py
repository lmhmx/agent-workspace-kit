#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可选的真实 Docker 容器冒烟测试（Docker 不可用时自动跳过）。

用法：
    python tests/test_docker_smoke.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CREATE_SCRIPT = REPO_ROOT / "scripts" / "create_project.py"


def _docker_available() -> bool:
    res = subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return res.returncode == 0


@unittest.skipUnless(_docker_available(), "Docker daemon 不可用，跳过容器冒烟测试")
class DockerSmokeTests(unittest.TestCase):
    def test_base_container_entrypoint_and_lint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "smoke_proj"
            cname = "kit_smoke_box_test"
            res = subprocess.run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "smoke_proj", "--container", cname, "--packs", "none"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            dctl = dest / "ai_src" / "docker_ctl.py"
            try:
                up_res = subprocess.run([sys.executable, str(dctl), "up", "--build"], capture_output=True, text=True, check=False)
                self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)

                lint_res = subprocess.run(
                    [sys.executable, str(dctl), "exec", "--no-tty", "--", "python", "/workspace/ai_src/lint.py", "--json"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
                self.assertTrue(json.loads(lint_res.stdout)["ok"])

                frz_base = subprocess.run([sys.executable, str(dctl), "freeze-base"], capture_output=True, text=True, check=False)
                self.assertEqual(frz_base.returncode, 0, msg=frz_base.stdout + frz_base.stderr)
                self.assertTrue((dest / ".docker" / "base" / "requirements.base.lock").is_file())

                frz_proj = subprocess.run([sys.executable, str(dctl), "freeze"], capture_output=True, text=True, check=False)
                self.assertEqual(frz_proj.returncode, 0, msg=frz_proj.stdout + frz_proj.stderr)
                self.assertTrue((dest / ".docker" / "requirements.lock").is_file())
            finally:
                subprocess.run([sys.executable, str(dctl), "down"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


if __name__ == "__main__":
    unittest.main()
