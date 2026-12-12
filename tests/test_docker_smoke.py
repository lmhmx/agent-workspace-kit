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
    try:
        res = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return False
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
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            try:
                base_res = subprocess.run(
                    ["docker", "compose", "--profile", "base", "build", "base-image"],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(base_res.returncode, 0, msg=base_res.stdout + base_res.stderr)

                up_res = subprocess.run(
                    ["docker", "compose", "up", "-d", "--build"],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)

                lint_res = subprocess.run(
                    ["docker", "compose", "exec", "-T", "box", "python", "/workspace/ai_src/lint.py", "--json"],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
                self.assertTrue(json.loads(lint_res.stdout)["ok"])

                frz_proj = subprocess.run(
                    ["docker", "compose", "exec", "-T", "box", "pip", "freeze"],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(frz_proj.returncode, 0, msg=frz_proj.stdout + frz_proj.stderr)
                self.assertTrue(bool(frz_proj.stdout.strip()))

                ro_res = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "exec",
                        "-T",
                        "box",
                        "python",
                        "-c",
                        "open('/workspace/reference/_ro_test','w')",
                    ],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertNotEqual(ro_res.returncode, 0, msg="/workspace/reference 应为只读挂载")

                rw_res = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "exec",
                        "-T",
                        "box",
                        "python",
                        "-c",
                        "from pathlib import Path; p=Path('/workspace/.ai-tmp/_rw_test'); p.write_text('ok'); p.unlink()",
                    ],
                    cwd=str(dest),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(rw_res.returncode, 0, msg=rw_res.stdout + rw_res.stderr)
            finally:
                subprocess.run(
                    ["docker", "compose", "down", "-v", "--remove-orphans", "--rmi", "local"],
                    cwd=str(dest),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )


if __name__ == "__main__":
    unittest.main()
