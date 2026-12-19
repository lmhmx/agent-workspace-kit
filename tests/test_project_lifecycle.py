#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.2.0 项目初始化、Plan-Apply 升级/回滚、--adopt、--docker、scan、doctor 与 docker build-image 回归测试。"""
from __future__ import annotations

import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    PLACEHOLDER_RE,
    REPO_ROOT,
    _awkit,
    _ensure_scripts_on_path,
    _tpl_version_and_series,
)


class ProjectLifecycleTests(unittest.TestCase):
    def test_kit_common_helpers_and_env_preservation(self) -> None:
        _ensure_scripts_on_path()
        from awkit import common as kit_common
        from awkit import plugin_runtime as rt

        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Windows", env={"WINDIR": r"D:\Windows"}, exists_fn=lambda p: p == "D:/Windows/Fonts"),
            "D:/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/mnt/c/Windows/Fonts"),
            "/mnt/c/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda _p: False),
            "",
        )
        self.assertEqual(kit_common.detect_host_uid_gid(system="Windows"), (0, 0))
        self.assertEqual(
            kit_common.sanitize_git_remote("https://user:secret@github.com/org/repo.git?token=abc"),
            "https://github.com/org/repo.git",
        )
        self.assertEqual(kit_common.COMPOSE_REL, ".docker/compose.yml")
        self.assertEqual(kit_common.DOCKER_ENV_REL, ".docker/.env")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".docker" / ".env"
            env_path.parent.mkdir(parents=True, exist_ok=True)
            env_path.write_text('\ufeffAPT_MIRROR="example.org"\nHOST_FONTS_DIR=\'old\'\n', encoding="utf-8")
            parsed = rt.read_docker_env(root)
            self.assertEqual(parsed["APT_MIRROR"], "example.org")
            self.assertEqual(parsed["HOST_FONTS_DIR"], "old")

            kit_common.write_docker_env(root, fonts_dir="D:/Fonts", uid_gid=(1000, 1000))
            env_data = rt.read_docker_env(root)
            self.assertEqual(env_data["APT_MIRROR"], "example.org")
            self.assertEqual(env_data["HOST_FONTS_DIR"], "D:/Fonts")
            self.assertEqual(env_data["HOST_UID"], "1000")
            self.assertEqual(env_data["HOST_GID"], "1000")

    def test_create_project_base_only_and_no_docker_e2e(self) -> None:
        tpl_ver, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            # 1) 默认 Docker 模式（纯净底座）
            dest = Path(tmp) / "base_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "base_proj", "--plugins", "none"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            root_files = {p.name for p in dest.iterdir() if p.is_file()}
            self.assertEqual(root_files, {".gitignore", "AGENTS.md", "README.md"})
            self.assertFalse((dest / "ai_src").exists())
            self.assertFalse((dest / "ai_docs").exists())
            self.assertFalse((dest / ".docker" / "base").exists())
            self.assertFalse((dest / ".agents").exists())
            self.assertTrue((dest / ".awkit" / "config.json").is_file())
            self.assertTrue((dest / ".awkit" / "manifest.json").is_file())
            self.assertTrue((dest / "docs" / "dev" / "decisions.md").is_file())
            self.assertTrue((dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((dest / ".docker" / "README.md").is_file())

            for fp in dest.rglob("*"):
                if fp.is_file() and "__pycache__" not in fp.parts:
                    self.assertFalse(PLACEHOLDER_RE.search(fp.read_text(encoding="utf-8", errors="ignore")))

            manifest = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], 3)
            self.assertEqual(manifest["kit_version"], tpl_ver)
            self.assertEqual(manifest["project"]["base_image"], f"common-ai-base:{series}")
            self.assertEqual(manifest["enabled_plugins"], [])
            self.assertTrue(manifest["part_b"]["sha256"])

            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)

            # 2) --no-docker 本机模式 + changelog
            host_dest = Path(tmp) / "host_proj"
            h_res = _awkit(["init", "--dest", str(host_dest), "--name", "host_proj", "--no-docker", "--plugins", "changelog"])
            self.assertEqual(h_res.returncode, 0, msg=h_res.stdout + h_res.stderr)
            self.assertFalse((host_dest / ".docker").exists())
            self.assertTrue((host_dest / ".awkit" / "events.jsonl").is_file())
            self.assertTrue((host_dest / ".awkit" / "changelog.md").is_file())
            h_manifest = json.loads((host_dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(h_manifest["docker"])
            self.assertEqual(_awkit(["check", "--dest", str(host_dest)]).returncode, 0)
            self.assertEqual(_awkit(["doctor", "--dest", str(host_dest)]).returncode, 0)

    def test_create_project_archive_existing_and_tags_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_dest = Path(tmp) / "bad_tags"
            bad_res = _awkit(["init", "--dest", str(bad_dest), "--name", "bad_tags", "--plugins", "none", "--tags", "algo:算法"])
            self.assertEqual(bad_res.returncode, 1)

            exist_dest = Path(tmp) / "existing_proj"
            exist_dest.mkdir(parents=True)
            (exist_dest / ".git").mkdir()
            (exist_dest / "old_script.py").write_text("print(1)\n", encoding="utf-8")
            ok_res = _awkit(
                [
                    "init",
                    "--dest",
                    str(exist_dest),
                    "--name",
                    "existing_proj",
                    "--plugins",
                    "changelog",
                    "--tags",
                    "algo:核心算法",
                    "--archive-existing",
                ]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((exist_dest / ".git").is_dir())
            self.assertTrue((exist_dest / "legacy" / "old_script.py").is_file())
            schema = json.loads((exist_dest / ".awkit" / "log_schema.json").read_text(encoding="utf-8"))
            self.assertIn("algo", schema["tags"])

    def test_upgrade_plan_apply_conflict_force_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "upg_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "upg_proj", "--plugins", "none"]).returncode, 0)

            # 在 Part A 添加 [U] 规则，修改 Part B 触发冲突
            agents_p = dest / "AGENTS.md"
            orig = agents_p.read_text(encoding="utf-8")
            tampered = orig.replace(
                "## A1. 项目约定与用户规则\n",
                "## A1. 项目约定与用户规则\n- [U] 升级必须保留的用户规则\n",
                1,
            ).replace("小步修改", "本地篡改PartB")
            agents_p.write_text(tampered, encoding="utf-8")

            chk = _awkit(["check", "--dest", str(dest)])
            self.assertEqual(chk.returncode, 1)
            self.assertIn("AGENTS.md.part-b.new", chk.stdout)

            upg_conflict = _awkit(["upgrade", "--dest", str(dest)])
            self.assertEqual(upg_conflict.returncode, 2, msg=upg_conflict.stdout + upg_conflict.stderr)
            self.assertTrue((dest / "AGENTS.md.part-b.new").is_file())
            manifest = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["upgrade_status"], "pending_merge")

            # --resolve 收口冲突并保留 [U] 规则
            res_ok = _awkit(["upgrade", "--dest", str(dest), "--resolve"])
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertFalse((dest / "AGENTS.md.part-b.new").exists())
            self.assertIn("- [U] 升级必须保留的用户规则", agents_p.read_text(encoding="utf-8"))
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

            # --force 强制覆盖 Part B 但仍保留 Part A
            agents_p.write_text(agents_p.read_text(encoding="utf-8").replace("本地篡改PartB", "再次篡改"), encoding="utf-8")
            frc = _awkit(["upgrade", "--dest", str(dest), "--force"])
            self.assertEqual(frc.returncode, 0, msg=frc.stdout + frc.stderr)
            after_frc = agents_p.read_text(encoding="utf-8")
            self.assertIn("小步修改", after_frc)
            self.assertIn("- [U] 升级必须保留的用户规则", after_frc)
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

    def test_upgrade_adopt_and_enable_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "adopt_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "adopt_proj", "--no-docker", "--plugins", "changelog"]).returncode,
                0,
            )
            (dest / ".awkit" / "manifest.json").unlink()
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 1)

            adopt_res = _awkit(["upgrade", "--dest", str(dest), "--adopt"])
            self.assertEqual(adopt_res.returncode, 0, msg=adopt_res.stdout + adopt_res.stderr)
            self.assertTrue((dest / ".awkit" / "manifest.json").is_file())
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

            # 为本机项目启用 Docker 与 Dev Container
            en_res = _awkit(["upgrade", "--dest", str(dest), "--docker", "--devcontainer"])
            self.assertEqual(en_res.returncode, 0, msg=en_res.stdout + en_res.stderr)
            self.assertTrue((dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((dest / ".docker" / ".env").is_file())
            self.assertTrue((dest / ".devcontainer" / "devcontainer.json").is_file())
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

    def test_awkit_cli_scan_doctor_docker_images_and_pyproject(self) -> None:
        pp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8-sig"))
        expected_ver = str(pp["project"]["version"])
        ver_res = _awkit(["--version"])
        self.assertEqual(ver_res.returncode, 0)
        self.assertIn(expected_ver, ver_res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "proj_one"
            p2 = root / "proj_two"
            self.assertEqual(_awkit(["init", "--dest", str(p1), "--name", "proj_one", "--no-docker", "--plugins", "changelog"]).returncode, 0)
            self.assertEqual(_awkit(["init", "--dest", str(p2), "--name", "proj_two", "--plugins", "report-cn"]).returncode, 0)

            scan_res = _awkit(["scan", str(root), "--json"])
            self.assertEqual(scan_res.returncode, 0, msg=scan_res.stdout + scan_res.stderr)
            sdata = json.loads(scan_res.stdout)
            self.assertEqual(sdata["count"], 2)
            self.assertEqual(sdata["summary"]["ok"], 2)

            doc_res = _awkit(["doctor", "--dest", str(p1), "--json"])
            self.assertEqual(doc_res.returncode, 0, msg=doc_res.stdout + doc_res.stderr)
            self.assertTrue(json.loads(doc_res.stdout)["ok"])

            imgs_res = _awkit(["docker", "list-images", "--dest", str(p2), "--json"])
            self.assertEqual(imgs_res.returncode, 0, msg=imgs_res.stdout + imgs_res.stderr)
            imgs_data = json.loads(imgs_res.stdout)
            names = {item["name"] for item in imgs_data["images"]}
            self.assertEqual(names, {"base", "report-cn"})

            dry_build = _awkit(["docker", "build-image", "--dest", str(p2), "--dry-run"])
            self.assertEqual(dry_build.returncode, 0, msg=dry_build.stdout + dry_build.stderr)
            self.assertIn("docker build", dry_build.stdout)


if __name__ == "__main__":
    unittest.main()
