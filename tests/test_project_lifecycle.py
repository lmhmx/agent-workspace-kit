#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v0.2.0 项目初始化、Plan-Apply 升级/回滚、--adopt、--docker、scan、doctor 与 docker build 回归测试。"""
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

            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)

            # 2) --no-docker 本机模式 + changelog
            host_dest = Path(tmp) / "host_proj"
            h_res = _awkit(["init", "--dest", str(host_dest), "--name", "host_proj", "--no-docker", "--plugins", "changelog"])
            self.assertEqual(h_res.returncode, 0, msg=h_res.stdout + h_res.stderr)
            self.assertFalse((host_dest / ".docker").exists())
            self.assertFalse((host_dest / ".awkit" / "plugins").exists())
            self.assertFalse((host_dest / ".awkit" / "scripts").exists())
            self.assertFalse((host_dest / ".awkit" / "tasks").exists())
            self.assertTrue((host_dest / ".awkit" / "events.jsonl").is_file())
            self.assertTrue((host_dest / "docs" / "dev" / "changelog.md").is_file())
            h_manifest = json.loads((host_dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(h_manifest["docker"])
            self.assertEqual(_awkit(["upgrade", "--dest", str(host_dest), "--check"]).returncode, 0)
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

            # 在 Part A 添加 @HUMAN 规则，修改 Part B 触发冲突
            agents_p = dest / "AGENTS.md"
            orig = agents_p.read_text(encoding="utf-8")
            tampered = orig.replace(
                "## A1. 项目约定与用户规则\n",
                "## A1. 项目约定与用户规则\n- @HUMAN 升级必须保留的用户规则\n",
                1,
            ).replace("小步修改", "本地篡改PartB")
            agents_p.write_text(tampered, encoding="utf-8")

            chk = _awkit(["upgrade", "--dest", str(dest), "--check"])
            self.assertEqual(chk.returncode, 1)
            self.assertIn("AGENTS.md.part-b.new", chk.stdout)

            upg_conflict = _awkit(["upgrade", "--dest", str(dest)])
            self.assertEqual(upg_conflict.returncode, 2, msg=upg_conflict.stdout + upg_conflict.stderr)
            self.assertTrue((dest / "AGENTS.md.part-b.new").is_file())
            manifest = json.loads((dest / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["upgrade_status"], "pending_merge")

            # --resolve 收口冲突并保留 @HUMAN 规则
            res_ok = _awkit(["upgrade", "--dest", str(dest), "--resolve"])
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertFalse((dest / "AGENTS.md.part-b.new").exists())
            self.assertIn("- @HUMAN 升级必须保留的用户规则", agents_p.read_text(encoding="utf-8"))
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)

            # --force 强制覆盖 Part B 但仍保留 Part A
            agents_p.write_text(agents_p.read_text(encoding="utf-8").replace("本地篡改PartB", "再次篡改"), encoding="utf-8")
            frc = _awkit(["upgrade", "--dest", str(dest), "--force"])
            self.assertEqual(frc.returncode, 0, msg=frc.stdout + frc.stderr)
            after_frc = agents_p.read_text(encoding="utf-8")
            self.assertIn("小步修改", after_frc)
            self.assertIn("- @HUMAN 升级必须保留的用户规则", after_frc)
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)

    def test_upgrade_adopt_and_enable_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "adopt_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "adopt_proj", "--no-docker", "--plugins", "changelog"]).returncode,
                0,
            )
            (dest / ".awkit" / "manifest.json").unlink()
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 1)

            adopt_res = _awkit(["upgrade", "--dest", str(dest), "--adopt"])
            self.assertEqual(adopt_res.returncode, 0, msg=adopt_res.stdout + adopt_res.stderr)
            self.assertTrue((dest / ".awkit" / "manifest.json").is_file())
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)

            # 为本机项目启用 Docker 与 Dev Container
            en_res = _awkit(["upgrade", "--dest", str(dest), "--docker", "--devcontainer"])
            self.assertEqual(en_res.returncode, 0, msg=en_res.stdout + en_res.stderr)
            self.assertTrue((dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((dest / ".docker" / ".env").is_file())
            self.assertTrue((dest / ".devcontainer" / "devcontainer.json").is_file())
            self.assertEqual(_awkit(["upgrade", "--dest", str(dest), "--check"]).returncode, 0)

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

            imgs_res = _awkit(["docker", "list", "--dest", str(p2), "--json"])
            self.assertEqual(imgs_res.returncode, 0, msg=imgs_res.stdout + imgs_res.stderr)
            imgs_data = json.loads(imgs_res.stdout)
            names = {item["name"] for item in imgs_data["images"]}
            self.assertEqual(names, {"base", "report-cn"})

            dry_build = _awkit(["docker", "build", "--dest", str(p2), "--dry-run"])
            self.assertEqual(dry_build.returncode, 0, msg=dry_build.stdout + dry_build.stderr)
            self.assertIn("docker build", dry_build.stdout)

    def test_wheel_bundling_run_flags_overrides_remote_tmp_and_hook_dest(self) -> None:
        import zipfile
        from awkit import docker_images

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 本地 wheel 打包验证（纯标准库，供 common-ai-base:1 离线预装）
            whl_path = docker_images.build_local_awkit_wheel(tmp_dir / "dist")
            self.assertTrue(whl_path.is_file())
            with zipfile.ZipFile(whl_path, "r") as zf:
                names = set(zf.namelist())
            self.assertFalse(any("__pycache__" in n for n in names))
            self.assertIn("awkit/cli.py", names)
            self.assertIn("awkit/docker_base/Dockerfile.base", names)
            self.assertIn("awkit/_bundled/template/AGENTS.md", names)
            self.assertIn("awkit/_bundled/plugins/changelog/plugin.json", names)
            self.assertTrue(any(n.endswith(".dist-info/METADATA") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/WHEEL") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/entry_points.txt") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/RECORD") for n in names))

            # 2) awkit run --dest 置于 <plugin> <tool> 之后
            proj = tmp_dir / "cli_polish_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "cli_polish_proj", "--plugins", "changelog,report-cn,sci-compute,remote-docker"]).returncode,
                0,
            )
            r1 = _awkit(["run", "changelog", "log_tool", "--dest", str(proj), "--", "validate"])
            self.assertEqual(r1.returncode, 0, msg=r1.stdout + r1.stderr)
            r2 = _awkit(["run", "changelog", "log_tool", "--dest", str(proj), "validate"])
            self.assertEqual(r2.returncode, 0, msg=r2.stdout + r2.stderr)

            # 3) awkit plugin export 单文件覆写对 checks/ 与 requirements.txt 均生效
            exp_chk = _awkit(["plugin", "export", "report-cn", "checks/check_markdown.py", "--dest", str(proj)])
            self.assertEqual(exp_chk.returncode, 0, msg=exp_chk.stdout + exp_chk.stderr)
            ov_chk = proj / ".awkit" / "plugins" / "report-cn" / "checks" / "check_markdown.py"
            ov_chk.write_text(
                'from awkit.lint_checks import LintContext\n'
                'NAME = "markdown"\n'
                'DESCRIPTION = "override"\n'
                'def run(ctx: LintContext):\n'
                '    return [], ["OVERRIDE_CHECK_MARKER"]\n',
                encoding="utf-8",
            )
            lint_ov = _awkit(["lint", "--dest", str(proj), "--only", "markdown", "--json"])
            self.assertEqual(lint_ov.returncode, 0, msg=lint_ov.stdout + lint_ov.stderr)
            self.assertIn("OVERRIDE_CHECK_MARKER", json.loads(lint_ov.stdout)["warnings"])

            exp_req = _awkit(["plugin", "export", "sci-compute", "requirements.txt", "--dest", str(proj)])
            self.assertEqual(exp_req.returncode, 0, msg=exp_req.stdout + exp_req.stderr)
            ov_req = proj / ".awkit" / "plugins" / "sci-compute" / "requirements.txt"
            ov_req.write_text("custom-override-pkg>=1.0\n", encoding="utf-8")
            sync_ov = _awkit(["plugin", "sync", "--dest", str(proj)])
            self.assertEqual(sync_ov.returncode, 0, msg=sync_ov.stdout + sync_ov.stderr)
            self.assertIn("custom-override-pkg>=1.0", (proj / ".docker" / "requirements.txt").read_text(encoding="utf-8"))

            # 4) remote-docker 使用 .awkit/tmp/ 且不残留 .ai-tmp/
            (proj / ".docker" / ".env").write_text(
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=mock-gpu\nREMOTE_PROJECT_DIR=/data/proj\n",
                encoding="utf-8",
            )
            rf = _awkit(["run", "remote-docker", "remote_docker", "--dest", str(proj), "--", "fetch", "deliverables/a.png", "--dry-run"])
            self.assertEqual(rf.returncode, 0, msg=rf.stdout + rf.stderr)
            self.assertIn(".awkit", rf.stdout)
            self.assertNotIn(".ai-tmp", rf.stdout)
            rb = _awkit(["run", "remote-docker", "remote_docker", "--dest", str(proj), "--", "run-bg", "--name", "j1", "--dry-run", "--", "python", "-V"])
            self.assertEqual(rb.returncode, 0, msg=rb.stdout + rb.stderr)
            self.assertIn(".awkit/tmp/remote-jobs", rb.stdout)
            self.assertNotIn(".ai-tmp", rb.stdout)

            # 5) awkit hook 支持 --dest
            hk = _awkit(["hook", "session-start", "--dest", str(proj)])
            self.assertEqual(hk.returncode, 0, msg=hk.stdout + hk.stderr)

    def test_upward_dest_discovery_disable_docker_fail_closed_and_multitier_images(self) -> None:
        import zipfile
        from awkit import docker_images
        from awkit import plugin_runtime as rt

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) Wheel 权限与双入口点验证
            whl_path = docker_images.build_local_awkit_wheel(tmp_dir / "dist_d041")
            with zipfile.ZipFile(whl_path, "r") as zf:
                ep_name = next(n for n in zf.namelist() if n.endswith(".dist-info/entry_points.txt"))
                ep_txt = zf.read(ep_name).decode("utf-8")
                self.assertIn("awkit = awkit.cli:main", ep_txt)
                self.assertIn("agent-workspace-kit = awkit.cli:main", ep_txt)
                self.assertFalse(any(n.endswith(".docker/.env") for n in zf.namelist()))

            # 2) 子目录向上自动发现 .awkit 项目根（不传 --dest）
            proj = tmp_dir / "sub_discover_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj), "--name", "sub_discover_proj", "--plugins", "report-cn"]).returncode, 0)
            nested_dir = proj / "src" / "deep" / "module"
            nested_dir.mkdir(parents=True, exist_ok=True)
            sub_brief = _awkit(["brief", "--json"], cwd=nested_dir)
            self.assertEqual(sub_brief.returncode, 0, msg=sub_brief.stdout + sub_brief.stderr)
            self.assertEqual(Path(json.loads(sub_brief.stdout)["root"]).resolve(), proj.resolve())
            self.assertEqual(_awkit(["lint"], cwd=nested_dir).returncode, 0)
            self.assertEqual(_awkit(["upgrade", "--check"], cwd=nested_dir).returncode, 0)

            # 3) 对称切换：Docker -> upgrade --no-docker -> upgrade --docker
            chk_nd = _awkit(["upgrade", "--dest", str(proj), "--no-docker", "--check"])
            self.assertEqual(chk_nd.returncode, 1)
            upg_nd = _awkit(["upgrade", "--dest", str(proj), "--no-docker"])
            self.assertEqual(upg_nd.returncode, 0, msg=upg_nd.stdout + upg_nd.stderr)
            self.assertFalse((proj / ".docker").exists())
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 0)
            self.assertEqual(_awkit(["lint", "--dest", str(proj)]).returncode, 0)

            upg_dk = _awkit(["upgrade", "--dest", str(proj), "--docker"])
            self.assertEqual(upg_dk.returncode, 0, msg=upg_dk.stdout + upg_dk.stderr)
            self.assertTrue((proj / ".docker" / "compose.yml").is_file())
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 0)

            # 4) upgrader 对损坏的已启用本地插件 fail-closed
            bad_plug = proj / ".awkit" / "plugins" / "broken-local"
            bad_plug.mkdir(parents=True, exist_ok=True)
            (bad_plug / "plugin.json").write_text("{broken json", encoding="utf-8")
            cfg_p = proj / ".awkit" / "config.json"
            cfg_obj = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg_obj["enabled_plugins"] = ["report-cn", "broken-local"]
            cfg_p.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.assertNotEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 0)
            cfg_obj["enabled_plugins"] = ["report-cn"]
            cfg_p.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            import shutil
            shutil.rmtree(bad_plug)

            # 5) 多级 base_from 镜像链拓扑规划与 AWKIT_VERSION 构建参数
            tier3_dir = proj / ".awkit" / "plugins" / "tier3-img"
            (tier3_dir / "docker").mkdir(parents=True, exist_ok=True)
            (tier3_dir / "SKILL.md").write_text("---\nname: tier3-img\ndescription: tier3\n---\n", encoding="utf-8")
            (tier3_dir / "docker" / "Dockerfile.base").write_text("ARG BASE_IMAGE=common-ai-report:1\nFROM ${BASE_IMAGE}\n", encoding="utf-8")
            (tier3_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "tier3-img",
                        "name": "Tier3",
                        "version": "0.1.0",
                        "requires_kit": ">=0.2.0",
                        "description": "3-tier base image test",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "base_image": "common-ai-tier3:1",
                                "base_from": "report-cn",
                                "base_dockerfile": "docker/Dockerfile.base",
                                "base_context": "docker",
                            }
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            cfg_obj["enabled_plugins"] = []
            cfg_p.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            sync_tier3 = _awkit(["plugin", "sync", "--dest", str(proj)])
            self.assertEqual(sync_tier3.returncode, 0, msg=sync_tier3.stdout + sync_tier3.stderr)

            plan_info = rt.resolve_docker_bootstrap_plan(proj)
            self.assertEqual(plan_info["box_base_image"], "common-ai-tier3:1")
            self.assertEqual([item["service"] for item in plan_info["base_chain"]], ["base", "report-cn", "tier3-img"])

            registry = docker_images.collect_base_images(proj)
            base_cmd = docker_images.build_image_command(registry["base"], registry=registry)
            self.assertTrue(any(a.startswith("AWKIT_VERSION=") for a in base_cmd), msg=base_cmd)
            tier3_cmd = docker_images.build_image_command(registry["tier3-img"], registry=registry)
            self.assertIn("BASE_IMAGE=common-ai-report:1", tier3_cmd)

    def test_disable_docker_devcontainer_cleanup_bad_base_from_and_local_digest(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_runtime as rt

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "audit2_life_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "audit2_life_proj", "--devcontainer"]).returncode,
                0,
            )
            self.assertTrue((proj / ".devcontainer" / "devcontainer.json").is_file())

            # 1) upgrade --no-docker 同时清理未改动的默认 .devcontainer/devcontainer.json，不留悬空引用
            upg_nd = _awkit(["upgrade", "--dest", str(proj), "--no-docker"])
            self.assertEqual(upg_nd.returncode, 0, msg=upg_nd.stdout + upg_nd.stderr)
            self.assertFalse((proj / ".docker").exists())
            self.assertFalse((proj / ".devcontainer").exists())

            # 2) 本地插件修改代码（不改 version）时 check 识别 digest 漂移并由 upgrade 刷新清单
            self.assertEqual(_awkit(["plugin", "new", "loc-plug", "--dest", str(proj), "--with-check", "--install"]).returncode, 0)
            m_before = json.loads((proj / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            d_before = m_before["plugins"]["loc-plug"]["digest"]
            chk_fp = proj / ".awkit" / "plugins" / "loc-plug" / "checks" / "check_loc_plug.py"
            chk_fp.write_text(chk_fp.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8")
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 1)
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj)]).returncode, 0)
            m_after = json.loads((proj / ".awkit" / "manifest.json").read_text(encoding="utf-8"))
            self.assertNotEqual(m_after["plugins"]["loc-plug"]["digest"], d_before)
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 0)

            # 3) 断裂的 base_from 在 resolve_docker_bootstrap_plan 显式报错，且 docker list / doctor 不抛未捕获异常
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--docker"]).returncode, 0)
            bad_img_dir = proj / ".awkit" / "plugins" / "bad-chain"
            (bad_img_dir / "docker").mkdir(parents=True, exist_ok=True)
            (bad_img_dir / "SKILL.md").write_text("---\nname: bad-chain\ndescription: x\n---\n", encoding="utf-8")
            (bad_img_dir / "docker" / "Dockerfile.base").write_text("FROM scratch\n", encoding="utf-8")
            (bad_img_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "bad-chain",
                        "name": "bad-chain",
                        "version": "0.1.0",
                        "requires_kit": ">=0.2.0",
                        "description": "broken base_from",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "base_image": "common-ai-bad:1",
                                "base_from": "missing-parent",
                                "base_dockerfile": "docker/Dockerfile.base",
                                "base_context": "docker",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                rt.resolve_docker_bootstrap_plan(proj)
            li_bad = _awkit(["docker", "list", "--dest", str(proj), "--json"])
            self.assertEqual(li_bad.returncode, 1)
            self.assertIn("missing-parent", json.loads(li_bad.stdout)["error"])
            sh_bad = _awkit(["docker", "show", "--dest", str(proj)])
            self.assertEqual(sh_bad.returncode, 1)
            doc_bad = _awkit(["doctor", "--dest", str(proj), "--json"])
            self.assertNotIn("Traceback", doc_bad.stderr)
            self.assertTrue(json.loads(doc_bad.stdout)["checks"]["docker"])

    def test_cli_consolidation_and_scan_batch_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_ok = root / "batch_clean"
            p_conf = root / "batch_conflict"
            self.assertEqual(_awkit(["init", "--dest", str(p_ok), "--name", "batch_clean", "--no-docker"]).returncode, 0)
            self.assertEqual(_awkit(["init", "--dest", str(p_conf), "--name", "batch_conflict", "--no-docker"]).returncode, 0)

            # 1) 已裁撤的冗余顶层命令（check / tools / task）必须拒绝，无参/带 --list 的 awkit run 输出插件工具清单
            for dropped in ("check", "tools", "task"):
                self.assertNotEqual(_awkit([dropped]).returncode, 0, msg=f"{dropped} 应已从顶层命令移除")
            r_list = _awkit(["run", "--list", "--dest", str(p_ok), "--json"])
            self.assertEqual(r_list.returncode, 0, msg=r_list.stdout + r_list.stderr)
            self.assertEqual(json.loads(r_list.stdout)["tools"], [])

            # 2) awkit scan --upgrade：自动升级无冲突项目，安全跳过有本地 Part B 冲突的项目
            for p in (p_ok, p_conf):
                mp = p / ".awkit" / "manifest.json"
                mobj = json.loads(mp.read_text(encoding="utf-8"))
                mobj["kit_version"] = "0.1.0"
                mp.write_text(json.dumps(mobj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            ag_conf = p_conf / "AGENTS.md"
            ag_conf.write_text(ag_conf.read_text(encoding="utf-8").replace("小步修改", "本地冲突修改"), encoding="utf-8")

            dry_scan = json.loads(_awkit(["scan", str(root), "--upgrade", "--dry-run", "--json"]).stdout)
            self.assertEqual(dry_scan["batch_summary"]["would_upgrade"], 1)
            self.assertEqual(dry_scan["batch_summary"]["skipped_conflict"], 1)

            apply_scan = json.loads(_awkit(["scan", str(root), "--upgrade", "--json"]).stdout)
            self.assertEqual(apply_scan["batch_summary"]["upgraded"], 1)
            self.assertEqual(apply_scan["batch_summary"]["skipped_conflict"], 1)
            self.assertFalse((p_conf / "AGENTS.md.part-b.new").exists(), "批量升级跳过冲突项目时不得遗留半成品 .new")
            self.assertEqual(_awkit(["upgrade", "--dest", str(p_ok), "--check"]).returncode, 0)

    def test_d045_init_git_override_stability_and_tail_dest(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            p_git = Path(tmp) / "git_proj"
            r_git_init = _awkit(
                ["init", "--dest", str(p_git), "--name", "git_proj", "--no-docker", "--git", "--plugins", "changelog,report-cn"]
            )
            self.assertEqual(r_git_init.returncode, 0, msg=r_git_init.stdout + r_git_init.stderr)
            self.assertTrue((p_git / ".git" / "hooks" / "pre-commit").is_file())
            doc_git = json.loads(_awkit(["doctor", "--dest", str(p_git), "--json"]).stdout)
            self.assertTrue(doc_git["ok"], msg=doc_git)
            self.assertEqual(doc_git["warnings"], [], msg=doc_git)

            ig_tmpl = subprocess.run(["git", "check-ignore", "-q", "src/tmpl_loader.py"], cwd=str(p_git), check=False)
            self.assertNotEqual(ig_tmpl.returncode, 0, "src/tmpl_*.py 不得被 .gitignore 误伤忽略")
            ig_tmp = subprocess.run(["git", "check-ignore", "-q", "tmp_scratch.log"], cwd=str(p_git), check=False)
            self.assertEqual(ig_tmp.returncode, 0, "tmp_* 临时文件应继续被 .gitignore 忽略")

            # awkit plugin export 单文件覆写导出及定制修改后，upgrade --check 不应误报失步
            r_exp = _awkit(["plugin", "export", "report-cn", "checks/terms/general.json", "--dest", str(p_git)])
            self.assertEqual(r_exp.returncode, 0, msg=r_exp.stdout + r_exp.stderr)
            self.assertEqual(_awkit(["upgrade", "--dest", str(p_git), "--check"]).returncode, 0)
            ov_fp = p_git / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json"
            ov_obj = json.loads(ov_fp.read_text(encoding="utf-8"))
            ov_obj["forbidden"] = list(ov_obj.get("forbidden", [])) + ["项目专属禁词ABC"]
            ov_fp.write_text(json.dumps(ov_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.assertEqual(
                _awkit(["upgrade", "--dest", str(p_git), "--check"]).returncode,
                0,
                "修改项目自有的内置插件单文件覆写后，upgrade --check 不应误报基线过期",
            )

            # awkit run 在省略 `--` 时也能正确提取后置的 --dest <dir>
            r_tail_dest = _awkit(["run", "changelog", "log_tool", "validate", "--dest", str(p_git)])
            self.assertEqual(r_tail_dest.returncode, 0, msg=r_tail_dest.stdout + r_tail_dest.stderr)


if __name__ == "__main__":
    unittest.main()
