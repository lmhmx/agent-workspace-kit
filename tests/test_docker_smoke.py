#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可选的真实 Docker 容器冒烟测试（v0.6.0 .docker/ 干净根目录、分层混合构建与 Sidecar，Docker 不可用时自动跳过）。

用法：
    python tests/test_docker_smoke.py -v
    AWKIT_DOCKER_REPORT_SMOKE=1 python tests/test_docker_smoke.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CREATE_SCRIPT = REPO_ROOT / "scripts" / "create_project.py"
COMPOSE_CMD = ["docker", "compose", "-f", ".docker/compose.yml"]


def _run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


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


def _compose_down(dest: Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        [*COMPOSE_CMD, "--profile", "*", "down", "-v", "--remove-orphans", "--rmi", "local"],
        cwd=str(dest),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@unittest.skipUnless(_docker_available(), "Docker daemon 不可用，跳过容器冒烟测试")
class DockerSmokeTests(unittest.TestCase):
    def test_base_container_and_plugin_requirements_autocollect(self) -> None:
        """验证 common-ai-base:0.6 构建、.docker/Dockerfile.dockerignore 白名单与 ai_plugins/*/requirements.txt 自动汇总安装。"""
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "smoke_proj"
            res = _run_cmd(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "smoke_proj", "--plugins", "none"]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            self.assertEqual({p.name for p in dest.iterdir() if p.is_file()}, {".gitignore", "AGENTS.md", "README.md"})

            # 放入最小插件验证 .docker/Dockerfile.dockerignore 与 BuildKit 自动汇总 ai_plugins/*/requirements.txt
            plug_dir = dest / "ai_plugins" / "tiny-dep"
            plug_dir.mkdir(parents=True, exist_ok=True)
            (plug_dir / "SKILL.md").write_text("---\nname: tiny-dep\ndescription: smoke dep\n---\n# tiny-dep\n", encoding="utf-8")
            (plug_dir / "requirements.txt").write_text("six\n", encoding="utf-8")
            (plug_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "tiny-dep",
                        "name": "Tiny Dep",
                        "version": "1.0.0",
                        "requires_kit": ">=0.6.0",
                        "description": "smoke test plugin dependency",
                        "activation": {"when": "Docker smoke dep check.", "skill": "SKILL.md"},
                        "contributions": {"docker": {"requirements_file": "requirements.txt"}},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_run_cmd([sys.executable, str(dest / "ai_src" / "lint.py"), "--sync-plugins"], cwd=dest).returncode, 0)

            try:
                base_res = _run_cmd([*COMPOSE_CMD, "--profile", "base", "build", "base-image"], cwd=dest)
                self.assertEqual(base_res.returncode, 0, msg=base_res.stdout + base_res.stderr)

                up_res = _run_cmd([*COMPOSE_CMD, "up", "-d", "--build"], cwd=dest)
                self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)

                # 验证插件 requirements.txt 已通过 .docker/Dockerfile.dockerignore 透传并自动装入 box
                six_res = _run_cmd(
                    [*COMPOSE_CMD, "exec", "-T", "box", "python", "-c", "import six; print(six.__version__)"],
                    cwd=dest,
                )
                self.assertEqual(six_res.returncode, 0, msg=six_res.stdout + six_res.stderr)
                self.assertTrue(bool(six_res.stdout.strip()))

                lint_res = _run_cmd(
                    [*COMPOSE_CMD, "exec", "-T", "box", "python", "/workspace/ai_src/lint.py", "--json"],
                    cwd=dest,
                )
                self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
                self.assertTrue(json.loads(lint_res.stdout)["ok"])

                frz_proj = _run_cmd([*COMPOSE_CMD, "exec", "-T", "box", "pip", "freeze"], cwd=dest)
                self.assertEqual(frz_proj.returncode, 0, msg=frz_proj.stdout + frz_proj.stderr)
                self.assertTrue(bool(frz_proj.stdout.strip()))

                ro_res = _run_cmd(
                    [
                        *COMPOSE_CMD,
                        "exec",
                        "-T",
                        "box",
                        "python",
                        "-c",
                        "open('/workspace/reference/_ro_test','w')",
                    ],
                    cwd=dest,
                )
                self.assertNotEqual(ro_res.returncode, 0, msg="/workspace/reference 应为只读挂载")

                rw_res = _run_cmd(
                    [
                        *COMPOSE_CMD,
                        "exec",
                        "-T",
                        "box",
                        "python",
                        "-c",
                        "from pathlib import Path; p=Path('/workspace/.ai-tmp/_rw_test'); p.write_text('ok'); p.unlink()",
                    ],
                    cwd=dest,
                )
                self.assertEqual(rw_res.returncode, 0, msg=rw_res.stdout + rw_res.stderr)

                if os.name == "posix" and hasattr(os, "getuid"):
                    uid_res = _run_cmd([*COMPOSE_CMD, "exec", "-T", "box", "id", "-u"], cwd=dest)
                    self.assertEqual(uid_res.returncode, 0, msg=uid_res.stdout + uid_res.stderr)
                    self.assertEqual(uid_res.stdout.strip(), str(os.getuid()))
            finally:
                _compose_down(dest)

    def test_multi_dir_image_and_container_isolation(self) -> None:
        """验证 .docker/compose.yml 顶层 name: 与 COMPOSE_PROJECT_NAME 防止多项目默认 stack 撞名为 docker，容器与本地镜像完全隔离。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dir_a = tmp_dir / "iso_alpha"
            dir_b = tmp_dir / "iso_beta"
            for dest, proj_name in ((dir_a, "iso_alpha"), (dir_b, "iso_beta")):
                res = _run_cmd(
                    [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", proj_name, "--plugins", "none"]
                )
                self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            try:
                base_res = _run_cmd([*COMPOSE_CMD, "--profile", "base", "build", "base-image"], cwd=dir_a)
                self.assertEqual(base_res.returncode, 0, msg=base_res.stdout + base_res.stderr)

                up_a = _run_cmd([*COMPOSE_CMD, "up", "-d", "--build"], cwd=dir_a)
                self.assertEqual(up_a.returncode, 0, msg=up_a.stdout + up_a.stderr)
                up_b = _run_cmd([*COMPOSE_CMD, "up", "-d", "--build"], cwd=dir_b)
                self.assertEqual(up_b.returncode, 0, msg=up_b.stdout + up_b.stderr)

                cid_a = _run_cmd([*COMPOSE_CMD, "ps", "-q", "box"], cwd=dir_a).stdout.strip()
                cid_b = _run_cmd([*COMPOSE_CMD, "ps", "-q", "box"], cwd=dir_b).stdout.strip()
                self.assertTrue(cid_a and cid_b, msg=f"容器 ID 为空: a={cid_a!r}, b={cid_b!r}")
                self.assertNotEqual(cid_a, cid_b)

                name_a = _run_cmd(["docker", "inspect", "--format", "{{.Name}}", cid_a]).stdout.strip()
                name_b = _run_cmd(["docker", "inspect", "--format", "{{.Name}}", cid_b]).stdout.strip()
                self.assertNotEqual(name_a, name_b)
                self.assertIn("iso_alpha", name_a)
                self.assertIn("iso_beta", name_b)

                img_a = _run_cmd(["docker", "inspect", "--format", "{{.Config.Image}}", cid_a]).stdout.strip()
                img_b = _run_cmd(["docker", "inspect", "--format", "{{.Config.Image}}", cid_b]).stdout.strip()
                self.assertNotEqual(img_a, img_b, msg=f"镜像标签撞名: {img_a} == {img_b}")

                (dir_a / ".ai-tmp" / "who.txt").write_text("alpha", encoding="utf-8")
                (dir_b / ".ai-tmp" / "who.txt").write_text("beta", encoding="utf-8")
                read_a = _run_cmd([*COMPOSE_CMD, "exec", "-T", "box", "cat", "/workspace/.ai-tmp/who.txt"], cwd=dir_a)
                read_b = _run_cmd([*COMPOSE_CMD, "exec", "-T", "box", "cat", "/workspace/.ai-tmp/who.txt"], cwd=dir_b)
                self.assertEqual(read_a.stdout.strip(), "alpha")
                self.assertEqual(read_b.stdout.strip(), "beta")

                if os.name == "posix" and hasattr(os, "getuid"):
                    uid_a = _run_cmd([*COMPOSE_CMD, "exec", "-T", "box", "id", "-u"], cwd=dir_a)
                    self.assertEqual(uid_a.returncode, 0, msg=uid_a.stdout + uid_a.stderr)
                    self.assertEqual(uid_a.stdout.strip(), str(os.getuid()))
            finally:
                _compose_down(dir_b)
                _compose_down(dir_a)

    def test_report_cn_compose_include_config(self) -> None:
        """快速验证 report-cn 通过 .docker/compose.yml 原生 include 与统一单容器 box（BASE_IMAGE + HOST_FONTS_DIR）正确解析。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "smoke_rc_cfg"
            res = _run_cmd(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "smoke_rc_cfg", "--plugins", "report-cn"]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            self.assertEqual({p.name for p in dest.iterdir() if p.is_file()}, {".gitignore", "AGENTS.md", "README.md"})

            custom_fonts = tmp_dir / "mock_host_fonts"
            custom_fonts.mkdir()
            (dest / ".docker" / ".env").write_text(f"HOST_FONTS_DIR={custom_fonts.as_posix()}\n", encoding="utf-8")

            cfg_res = _run_cmd(
                [*COMPOSE_CMD, "--profile", "base", "config", "--format", "json"],
                cwd=dest,
            )
            self.assertEqual(cfg_res.returncode, 0, msg=cfg_res.stdout + cfg_res.stderr)
            cfg = json.loads(cfg_res.stdout)
            self.assertEqual(cfg.get("name"), "smoke_rc_cfg")
            services = cfg.get("services", {})
            for svc in ("base-image", "box", "report-base"):
                self.assertIn(svc, services, msg=f"compose config 缺少服务: {svc}")
            self.assertNotIn("report", services, msg="已收敛为统一单容器 box，不应存在独立 report 服务")
            self.assertEqual(services["base-image"].get("image"), "common-ai-base:0.6")
            self.assertEqual(services["report-base"].get("image"), "common-ai-report:0.6")
            box_args = (services["box"].get("build") or {}).get("args") or {}
            self.assertEqual(box_args.get("BASE_IMAGE"), "common-ai-report:0.6")
            # 确认 .docker/.env 中的 HOST_FONTS_DIR 透传至统一 box 服务只读字体挂载
            box_vols = services["box"].get("volumes") or []
            self.assertTrue(
                any("mock_host_fonts" in str(v.get("source", "") if isinstance(v, dict) else v) for v in box_vols),
                msg=f".docker/.env HOST_FONTS_DIR 未透传至 box 服务挂载: {box_vols}",
            )

    @unittest.skipUnless(
        os.environ.get("AWKIT_DOCKER_REPORT_SMOKE") == "1",
        "设置 AWKIT_DOCKER_REPORT_SMOKE=1 以启用 report-cn 统一单容器 box 排版镜像与工具链冒烟测试",
    )
    def test_report_cn_unified_box_layered_build_and_fonts_hook(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "smoke_report_cn"
            res = _run_cmd(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "smoke_report_cn", "--plugins", "report-cn"]
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            try:
                base_res = _run_cmd([*COMPOSE_CMD, "--profile", "base", "build", "base-image"], cwd=dest)
                self.assertEqual(base_res.returncode, 0, msg=base_res.stdout + base_res.stderr)

                rep_res = _run_cmd([*COMPOSE_CMD, "--profile", "base", "build", "report-base"], cwd=dest)
                self.assertEqual(rep_res.returncode, 0, msg=rep_res.stdout + rep_res.stderr)

                up_res = _run_cmd([*COMPOSE_CMD, "up", "-d", "--build"], cwd=dest)
                self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)

                hook_res = _run_cmd(
                    [*COMPOSE_CMD, "exec", "-T", "box", "test", "-r", "/etc/kit-entrypoint.d/10-fonts.sh"],
                    cwd=dest,
                )
                self.assertEqual(hook_res.returncode, 0, msg="缺少 10-fonts.sh 启动钩子")

                for tool_cmd in (
                    ["pandoc", "--version"],
                    ["xelatex", "--version"],
                    ["python", "-c", "import pymupdf; print(pymupdf.version)"],
                ):
                    chk = _run_cmd(
                        [*COMPOSE_CMD, "exec", "-T", "box", *tool_cmd],
                        cwd=dest,
                    )
                    self.assertEqual(chk.returncode, 0, msg=f"{tool_cmd} 失败: {chk.stdout}\n{chk.stderr}")

                lint_res = _run_cmd(
                    [*COMPOSE_CMD, "exec", "-T", "box", "python", "/workspace/ai_src/lint.py", "--json"],
                    cwd=dest,
                )
                self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
                self.assertTrue(json.loads(lint_res.stdout)["ok"])
            finally:
                _compose_down(dest)


if __name__ == "__main__":
    unittest.main()
