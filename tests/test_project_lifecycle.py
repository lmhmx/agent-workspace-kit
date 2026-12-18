#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目派生、Plan-Apply 升级/回滚、内置/第三方插件升级保留、--adopt 与 awkit CLI 回归测试。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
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
    CREATE_SCRIPT,
    PLACEHOLDER_RE,
    PLUGINS_DIR,
    REPO_ROOT,
    UPGRADE_SCRIPT,
    _awkit,
    _ensure_scripts_on_path,
    _run,
    _snapshot_tree,
    _tpl_version_and_series,
)


class ProjectLifecycleTests(unittest.TestCase):
    def test_kit_common_helpers_and_digest_parity(self) -> None:
        _ensure_scripts_on_path()
        import kit_common
        from scripts.kit import common as pkg_common

        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Windows", env={"WINDIR": r"D:\Windows"}, exists_fn=lambda p: p == "D:/Windows/Fonts"),
            "D:/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/mnt/c/Windows/Fonts"),
            "/mnt/c/Windows/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda p: p == "/usr/share/fonts"),
            "/usr/share/fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Darwin", env={}, exists_fn=lambda p: p == "/System/Library/Fonts"),
            "/System/Library/Fonts",
        )
        self.assertEqual(
            kit_common.detect_host_fonts_dir(system="Linux", env={}, exists_fn=lambda _p: False),
            "",
        )
        self.assertEqual(kit_common.detect_host_uid_gid(system="Windows"), (0, 0))

        self.assertEqual(
            pkg_common.sanitize_git_remote("https://user:secret@github.com/org/repo.git?token=abc"),
            "https://github.com/org/repo.git",
        )
        self.assertEqual(
            pkg_common.sanitize_git_remote("git@github.com:org/repo.git"),
            "git@github.com:org/repo.git",
        )
        for local_url in ("C:\\Users\\demo\\repo", "/home/demo/repo", "file:///tmp/repo", "../relative"):
            self.assertEqual(pkg_common.sanitize_git_remote(local_url), "")

        self.assertEqual(pkg_common.COMPOSE_REL, ".docker/compose.yml")
        self.assertEqual(pkg_common.DOCKER_ENV_REL, ".docker/.env")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".docker" / ".env"
            env_path.parent.mkdir(parents=True, exist_ok=True)
            env_path.write_text('\ufeffAPT_MIRROR="example.org"\nHOST_FONTS_DIR=\'old\'\n', encoding="utf-8")
            parsed = kit_common.read_docker_env(root)
            self.assertEqual(parsed["APT_MIRROR"], "example.org")
            self.assertEqual(parsed["HOST_FONTS_DIR"], "old")

            kit_common.write_docker_env(root, fonts_dir="D:/Fonts", uid_gid=(1000, 1000))
            self.assertFalse((root / ".env").exists())
            env_data = kit_common.read_docker_env(root)
            self.assertEqual(env_data["APT_MIRROR"], "example.org")
            self.assertEqual(env_data["HOST_FONTS_DIR"], "D:/Fonts")
            self.assertEqual(env_data["HOST_UID"], "1000")
            self.assertEqual(env_data["HOST_GID"], "1000")
            self.assertEqual(kit_common.read_root_env(root), env_data)

            # sha256_dir 忽略 __pycache__ 并规范化 CRLF，与 template/ai_src/lint_checks 一致
            pdir = root / "sample_plug"
            (pdir / "__pycache__").mkdir(parents=True)
            (pdir / "__pycache__" / "junk.pyc").write_bytes(b"pyc")
            (pdir / "a.txt").write_bytes(b"hello\r\nworld\r\n")
            d1 = pkg_common.sha256_dir(pdir)
            (pdir / "a.txt").write_bytes(b"hello\nworld\n")
            d2 = pkg_common.sha256_dir(pdir)
            self.assertEqual(d1, d2)

    def test_create_project_base_only_e2e(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import migrations as kit_migrations

        list_res = _run([sys.executable, str(CREATE_SCRIPT), "--list-plugins"])
        self.assertEqual(list_res.returncode, 0, msg=list_res.stdout + list_res.stderr)
        for pid in ("sci-compute", "report-cn", "changelog", "agent-hooks", "remote-docker", "vscode-devcontainer"):
            self.assertIn(pid, list_res.stdout)
        self.assertNotIn("parallel", list_res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dry_dest = tmp_dir / "dry_proj"
            dry_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dry_dest), "--name", "dry_proj", "--dry-run"])
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertFalse(dry_dest.exists())

            self.assertNotEqual(_run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad1"), "--name", "BadName"]).returncode, 0)
            self.assertNotEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad2"), "--name", "ok_name", "--plugins", "unknown-plugin"]).returncode,
                0,
            )
            self.assertNotEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(REPO_ROOT.parent), "--name", "badp"]).returncode,
                0,
            )

            dest = tmp_dir / "base_proj"
            ok_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "base_proj", "--plugins", "none"])
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)

            tpl_ver, img_major = _tpl_version_and_series()
            # 干净的 3 文件项目根目录：无 compose.yml / .dockerignore / .env 污染
            root_files = {p.name for p in dest.iterdir() if p.is_file()}
            self.assertEqual(root_files, {".gitignore", "AGENTS.md", "README.md"}, f"派生项目根目录存在多余文件: {root_files}")

            for rel in ("src", "docs", "reference", "deliverables", "ai_docs/topics", "ai_plugins", ".ai-tmp"):
                self.assertTrue((dest / rel).is_dir(), f"缺少标准目录: {rel}")
            self.assertTrue((dest / "reference" / ".gitkeep").is_file())
            self.assertTrue((dest / "ai_plugins" / ".gitkeep").is_file())
            self.assertTrue((dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((dest / ".docker" / "Dockerfile.dockerignore").is_file())
            self.assertTrue((dest / ".docker" / ".env").is_file(), "--plugins none 也必须自动生成自说明 .docker/.env")
            env_init_txt = (dest / ".docker" / ".env").read_text(encoding="utf-8")
            self.assertIn("DOCKER_TARGET", env_init_txt)
            self.assertIn("# --- 人类配置区", env_init_txt)
            self.assertIn("# --- 脚本自动维护区", env_init_txt)
            self.assertTrue((dest / "ai_src" / "hook_bus.py").is_file())
            self.assertTrue((dest / "ai_src" / "lint_checks" / "_plugin_runtime.py").is_file())

            for fp in dest.rglob("*"):
                if not fp.is_file() or "__pycache__" in fp.parts:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                self.assertFalse(PLACEHOLDER_RE.search(txt), f"存在未替换占位符或插槽: {fp}")

            manifest_p = dest / "ai_docs" / ".kit-manifest.json"
            self.assertTrue(manifest_p.is_file())
            manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], 2)
            self.assertIs(manifest["docker"], True)
            self.assertEqual(manifest["kit_version"], tpl_ver)
            self.assertEqual(manifest["plugins"], {})
            self.assertEqual(manifest["applied_migrations"], kit_migrations.all_migration_ids())
            self.assertEqual(manifest["upgrade_status"], "complete")
            self.assertEqual(manifest["pending_conflicts"], [])
            self.assertNotIn("container", manifest["project"])

            dest_agents = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"> **模板基线** 🔒：`v{tpl_ver}`\n", dest_agents)
            self.assertNotIn("common-ai-", dest_agents)
            dest_df = (dest / ".docker" / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn(f"ARG BASE_IMAGE=common-ai-base:{img_major}", dest_df)
            self.assertIn("FROM ${BASE_IMAGE}", dest_df)

            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("name: ${COMPOSE_PROJECT_NAME:-base_proj}", compose_txt)
            self.assertIn(f"BASE_IMAGE: common-ai-base:{img_major}", compose_txt)
            self.assertNotIn("HOST_FONTS_DIR", compose_txt)
            box_sec = compose_txt.split("\n  box:\n", 1)[1]
            self.assertIsNone(re.search(r"^\s*image\s*:", box_sec, re.MULTILINE))

            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)
            brief_data = json.loads(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--brief", "--json"]).stdout)
            self.assertTrue(brief_data["ok"])
            self.assertEqual(brief_data["plugins"], [])

            # 未安装插件的 CLI 参数应由 argparse 拦截
            self.assertNotEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--tex", "docs/a.tex"]).returncode, 0)

            # 项目自建 lint_checks/check_custom.py 仍可自治运行
            (dest / "ai_src" / "lint_checks" / "check_custom.py").write_text(
                'NAME = "custom"\n'
                'DESCRIPTION = "自定义检查"\n'
                'CLI_TRIGGERS = ("custom_flag",)\n'
                'def register_args(parser):\n'
                '    parser.add_argument("--custom-flag", default="")\n'
                'def run(ctx):\n'
                '    val = getattr(ctx.args, "custom_flag", "")\n'
                '    return [f"自定义检查触发:{val}"], []\n',
                encoding="utf-8",
            )
            cfg_path = dest / "ai_docs" / "lint_config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["enabled"].append("custom")
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            custom_res = _run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "custom", "--custom-flag", "abc"])
            self.assertEqual(custom_res.returncode, 1)
            self.assertIn("自定义检查触发:abc", custom_res.stdout)

    def test_create_project_plugins_selection_and_tags_guard(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import plugins as kit_plugins

        builtin = kit_plugins.discover_builtin_plugins()
        self.assertEqual(kit_plugins.resolve_plugin_specs(None, builtin), [])
        self.assertEqual(kit_plugins.resolve_plugin_specs(["none"], builtin), [])
        self.assertEqual(
            sorted(x[0] for x in kit_plugins.resolve_plugin_specs(["all"], builtin)),
            ["agent-hooks", "changelog", "remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"],
        )
        self.assertEqual(
            sorted(x[0] for x in kit_plugins.resolve_plugin_specs(["all,-report-cn"], builtin)),
            ["agent-hooks", "changelog", "remote-docker", "sci-compute", "vscode-devcontainer"],
        )
        with self.assertRaises(ValueError):
            kit_plugins.resolve_plugin_specs(["none,sci-compute"], builtin)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # --tags 未启用 changelog 时阻断
            self.assertNotEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / "bad_tags"), "--name", "bad_tags", "--tags", "foo:bar"]).returncode,
                0,
            )

            # --plugins all 装配全部 6 个内置插件、保持干净 3 文件根目录并通过 governance 零告警校验
            all_dest = tmp_dir / "all_plugs"
            res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(all_dest), "--name", "all_plugs", "--plugins", "all"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            all_root_files = {p.name for p in all_dest.iterdir() if p.is_file()}
            self.assertEqual(all_root_files, {".gitignore", "AGENTS.md", "README.md"}, f"--plugins all 根目录存在多余文件: {all_root_files}")
            m = json.loads((all_dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                sorted(m["plugins"].keys()),
                ["agent-hooks", "changelog", "remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"],
            )
            lint_data = json.loads(_run([sys.executable, str(all_dest / "ai_src" / "lint.py"), "--json"]).stdout)
            self.assertTrue(lint_data["ok"], msg=lint_data)
            self.assertEqual(lint_data["warnings"], [], msg=lint_data)

            # 重复 --plugins 传参等价于逗号分隔
            rep_dest = tmp_dir / "rep_plugs"
            rep_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(rep_dest), "--name", "rep_plugs", "--plugins", "sci-compute", "--plugins", "report-cn"]
            )
            self.assertEqual(rep_res.returncode, 0, msg=rep_res.stdout + rep_res.stderr)
            rep_m = json.loads((rep_dest / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(rep_m["plugins"].keys()), ["report-cn", "sci-compute"])

    def test_create_project_archive_existing_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "existing_proj"
            (dest / "notes").mkdir(parents=True)
            (dest / ".git").mkdir()
            (dest / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (dest / "old_script.py").write_text('MSG = "{{PROJECT_NAME}}"\n', encoding="utf-8")
            (dest / "notes" / "memo.txt").write_text("原有笔记内容\n", encoding="utf-8")

            dry_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--dry-run"])
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertIn("legacy/", dry_res.stdout)
            self.assertFalse((dest / "legacy").exists())

            cancel_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj"], input_text="n\n")
            self.assertNotEqual(cancel_res.returncode, 0)
            self.assertFalse((dest / "legacy").exists())

            eof_res = _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj"], input_text="")
            self.assertNotEqual(eof_res.returncode, 0)
            self.assertIn("--archive-existing", eof_res.stdout)

            ok_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--plugins", "none"],
                input_text="y\n",
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((dest / ".git" / "HEAD").is_file())
            self.assertFalse((dest / "legacy" / ".git").exists())
            self.assertEqual((dest / "legacy" / "old_script.py").read_text(encoding="utf-8"), 'MSG = "{{PROJECT_NAME}}"\n')
            self.assertIn("legacy/", (dest / "README.md").read_text(encoding="utf-8"))
            self.assertEqual(_run([sys.executable, str(dest / "ai_src" / "lint.py")]).returncode, 0)

            # 已有 legacy/ 时自动生成带时间戳目录
            (dest / "extra_new.txt").write_text("新文件\n", encoding="utf-8")
            re_res = _run(
                [sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "existing_proj", "--plugins", "none", "--archive-existing"]
            )
            self.assertEqual(re_res.returncode, 0, msg=re_res.stdout + re_res.stderr)
            ts_archives = [p for p in dest.iterdir() if p.is_dir() and p.name.startswith("legacy_")]
            self.assertEqual(len(ts_archives), 1)
            self.assertTrue((ts_archives[0] / "extra_new.txt").is_file())

            # reserved_archive_names 拒绝 ai_src / ai_plugins / .devcontainer / .agents
            for bad_arch in ("ai_src", "ai_plugins", ".devcontainer", ".agents"):
                self.assertNotEqual(
                    _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(tmp_dir / f"bad_{bad_arch.lstrip('.')}"), "--name", "ab", "--archive-dir", bad_arch]).returncode,
                    0,
                )

    def test_upgrade_plan_apply_parity_conflict_force_and_rollback(self) -> None:
        _ensure_scripts_on_path()
        import upgrade_project
        from scripts.kit import common as kit_common
        from scripts.kit import upgrader as kit_upgrader

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dest = tmp_dir / "pa_parity"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dest), "--name", "pa_parity", "--plugins", "report-cn"]).returncode,
                0,
            )

            # 1) 同步态 --check / --diff 零写入返回 0
            snap_synced = _snapshot_tree(dest)
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--check"]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--diff"]).returncode, 0)
            self.assertEqual(_snapshot_tree(dest), snap_synced)

            # 2) 构造落后受管文件（.docker/Dockerfile.dockerignore -> overwrite）+ 本地漂移受管文件（ai_src/lint.py -> conflict）+ 新增 bridges/devcontainer
            di_rel = ".docker/Dockerfile.dockerignore"
            di_p = dest / ".docker" / "Dockerfile.dockerignore"
            di_p.write_text(di_p.read_text(encoding="utf-8") + "# stale-managed\n", encoding="utf-8", newline="\n")
            manifest_p = dest / "ai_docs" / ".kit-manifest.json"
            m_obj = json.loads(manifest_p.read_text(encoding="utf-8"))
            m_obj["managed"][di_rel] = kit_common.sha256_file(di_p)
            manifest_p.write_text(json.dumps(m_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            lint_p = dest / "ai_src" / "lint.py"
            orig_local_lint = lint_p.read_text(encoding="utf-8") + "\n# local-tweak\n"
            lint_p.write_text(orig_local_lint, encoding="utf-8", newline="\n")

            # TOOLS.md 自定义区追加脚本，升级必须无冲突保留
            tools_p = dest / "ai_src" / "TOOLS.md"
            tools_p.write_text(tools_p.read_text(encoding="utf-8") + "| 自定义 | `my_helper.py` | 业务辅助 | `python ai_src/my_helper.py` |\n", encoding="utf-8")

            snap_drifted = _snapshot_tree(dest)
            plan = kit_upgrader.plan_upgrade(dest, bridges_raw="claude", devcontainer=True)
            diff_text = "".join(kit_upgrader.format_upgrade_diffs(plan))
            cli_diff = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--bridges", "claude", "--devcontainer", "--diff"])
            self.assertEqual(cli_diff.returncode, 0, msg=cli_diff.stdout + cli_diff.stderr)
            self.assertEqual(_snapshot_tree(dest), snap_drifted)
            for hdr in (f"+++ b/{di_rel}", "+++ b/CLAUDE.md", "+++ b/.devcontainer/devcontainer.json", "[conflict -> ai_src/lint.py.new]"):
                self.assertIn(hdr, diff_text)
                self.assertIn(hdr, cli_diff.stdout)

            chk_fail = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--bridges", "claude", "--devcontainer", "--check"])
            self.assertEqual(chk_fail.returncode, 1)
            self.assertEqual(_snapshot_tree(dest), snap_drifted)

            # 执行 apply_upgrade 并验证逐字节一致 + .docker/compose.yml include 完整保留
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = kit_upgrader.apply_upgrade(plan)
            self.assertEqual(rc, 2)
            self.assertEqual(di_p.read_bytes(), plan.staged_managed_bytes[di_rel])
            self.assertEqual((dest / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"), plan.planned_devcontainer)
            self.assertEqual((dest / "ai_src" / "lint.py").read_text(encoding="utf-8"), orig_local_lint)
            self.assertEqual((dest / "ai_src" / "lint.py.new").read_bytes(), plan.staged_managed_bytes["ai_src/lint.py"])
            self.assertIn("my_helper.py", tools_p.read_text(encoding="utf-8"))
            upgraded_compose = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("../ai_plugins/report-cn/compose.plugin.yml", upgraded_compose)
            self.assertIn("BASE_IMAGE: common-ai-report:", upgraded_compose)
            self.assertIn("HOST_FONTS_DIR", upgraded_compose)

            # 3) --resolve 保留本地改动收口；governance 识别 resolved_conflicts 不再反复报漂移告警；随后二次制造冲突自愈
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--resolve"]).returncode, 0)
            self.assertFalse((dest / "ai_src" / "lint.py.new").exists())
            self.assertIn("# local-tweak", lint_p.read_text(encoding="utf-8"))
            gov_after_res = json.loads(_run([sys.executable, str(dest / "ai_src" / "lint.py"), "--only", "governance", "--json"], cwd=dest).stdout)
            self.assertTrue(gov_after_res["ok"], msg=gov_after_res)
            self.assertFalse(any("ai_src/lint.py" in w for w in gov_after_res["warnings"]), msg=gov_after_res["warnings"])
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest)]).returncode, 0)

            # 脏 Git 工作区阻断 + --allow-dirty 放行
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            dirty_blk = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest)])
            self.assertNotEqual(dirty_blk.returncode, 0)
            self.assertIn("--allow-dirty", dirty_blk.stderr)

            lint_p.write_text(orig_local_lint + "\n# second-edit\n", encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"]).returncode, 2)
            shutil.copy2(dest / "ai_src" / "lint.py.new", lint_p)
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"]).returncode, 0)
            self.assertFalse((dest / "ai_src" / "lint.py.new").exists())

            # 降级拒绝
            m_dg = json.loads(manifest_p.read_text(encoding="utf-8"))
            m_dg["kit_version"] = "9.9.9"
            manifest_p.write_text(json.dumps(m_dg, ensure_ascii=False, indent=2), encoding="utf-8")
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(dest), "--allow-dirty"]).returncode, 1)

            # 4) _RollbackGuard 在升级写入中途异常时完整回滚所有文件与目录
            rb_proj = tmp_dir / "t2_rollback"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(rb_proj), "--name", "rb_proj", "--plugins", "none"]).returncode,
                0,
            )
            rb_snap_before = _snapshot_tree(rb_proj)
            buf_out = io.StringIO()
            buf_err = io.StringIO()
            with (
                mock.patch.object(kit_upgrader, "write_manifest", side_effect=RuntimeError("injected-mid-upgrade-error")),
                mock.patch.object(sys, "argv", ["upgrade_project.py", "--dest", str(rb_proj), "--bridges", "claude", "--devcontainer"]),
                contextlib.redirect_stdout(buf_out),
                contextlib.redirect_stderr(buf_err),
            ):
                rb_rc = upgrade_project.main()
            self.assertEqual(rb_rc, 1, msg=buf_out.getvalue() + buf_err.getvalue())
            self.assertIn("已自动回滚变更", buf_err.getvalue())
            self.assertEqual(_snapshot_tree(rb_proj), rb_snap_before)
            self.assertFalse((rb_proj / ".devcontainer").exists())
            self.assertFalse((rb_proj / "CLAUDE.md").exists())

    def test_upgrade_builtin_plugin_update_conflict_and_local_preservation(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import common as kit_common

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "plug_up_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(proj), "--name", "plug_up_proj", "--plugins", "sci-compute"]).returncode,
                0,
            )

            # 添加一个本地第三方插件（source == "local"）
            local_src = tmp_dir / "local-demo"
            local_src.mkdir()
            (local_src / "SKILL.md").write_text("---\nname: local-demo\ndescription: local plugin\n---\n# local-demo\n", encoding="utf-8")
            (local_src / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "local-demo",
                        "name": "Local Demo",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "local third-party plugin",
                        "activation": {"when": "测试本地插件保留时激活。", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["plugin", "add", str(local_src), "--dest", str(proj)]).returncode, 0)
            local_marker = proj / "ai_plugins" / "local-demo" / "user_note.txt"
            local_marker.write_text("do-not-touch\n", encoding="utf-8")

            # 1) 模拟旧版未改动内置插件（修改 SKILL.md 并把其新摘要记入 manifest 模拟“上游有新版本，本地未改动”）
            sci_skill = proj / "ai_plugins" / "sci-compute" / "SKILL.md"
            orig_sci_skill = sci_skill.read_text(encoding="utf-8")
            sci_skill.write_text(orig_sci_skill + "\n# simulated-older-upstream\n", encoding="utf-8")
            manifest_p = proj / "ai_docs" / ".kit-manifest.json"
            m = json.loads(manifest_p.read_text(encoding="utf-8"))
            m["plugins"]["sci-compute"]["digest"] = kit_common.sha256_dir(proj / "ai_plugins" / "sci-compute")
            manifest_p.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")

            up_clean = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)])
            self.assertEqual(up_clean.returncode, 0, msg=up_clean.stdout + up_clean.stderr)
            self.assertEqual(sci_skill.read_text(encoding="utf-8"), orig_sci_skill)
            # 本地第三方插件完整保留
            self.assertEqual(local_marker.read_text(encoding="utf-8"), "do-not-touch\n")

            # 2) 本地改动内置插件（digest 不匹配 manifest）-> 升级返回 2 保护本地版本，--resolve 确认收口
            sci_skill.write_text(orig_sci_skill + "\n# user-local-custom\n", encoding="utf-8")
            up_conf = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)])
            self.assertEqual(up_conf.returncode, 2, msg=up_conf.stdout + up_conf.stderr)
            self.assertIn("# user-local-custom", sci_skill.read_text(encoding="utf-8"))
            self.assertTrue((proj / "ai_plugins" / "sci-compute.new").is_dir())
            self.assertEqual(local_marker.read_text(encoding="utf-8"), "do-not-touch\n")

            res_ok = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj), "--resolve"])
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertFalse((proj / "ai_plugins" / "sci-compute.new").exists())
            self.assertIn("# user-local-custom", sci_skill.read_text(encoding="utf-8"))
            gov_plug_res = json.loads(_run([sys.executable, str(proj / "ai_src" / "lint.py"), "--only", "governance", "--json"], cwd=proj).stdout)
            self.assertTrue(gov_plug_res["ok"], msg=gov_plug_res)
            self.assertFalse(any("sci-compute" in w for w in gov_plug_res["warnings"]), msg=gov_plug_res["warnings"])
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(proj)]).returncode, 0)

            # 3) 跨版本 requires_kit 校验对象必须为目标派生项目自身版本（不得误用外层模板版本放行不兼容插件）
            old_proj = tmp_dir / "old_kit_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(old_proj), "--name", "old_kit_proj", "--plugins", "none"]).returncode,
                0,
            )
            tpl_ver_cur, _ = _tpl_version_and_series()
            sci_req = json.loads((PLUGINS_DIR / "sci-compute" / "plugin.json").read_text(encoding="utf-8"))["requires_kit"].lstrip(">=")
            old_agents = (old_proj / "AGENTS.md").read_text(encoding="utf-8").replace(f"`v{tpl_ver_cur}`", "`v0.0.1`", 1)
            (old_proj / "AGENTS.md").write_text(old_agents, encoding="utf-8")
            old_m = json.loads((old_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            old_m["kit_version"] = "0.0.1"
            (old_proj / "ai_docs" / ".kit-manifest.json").write_text(json.dumps(old_m, indent=2), encoding="utf-8")
            add_incompat = _awkit(["plugin", "add", "sci-compute", "--dest", str(old_proj)])
            self.assertNotEqual(add_incompat.returncode, 0)
            self.assertIn(sci_req, add_incompat.stderr)

    def test_upgrade_adopt_devcontainer_and_env_preservation(self) -> None:
        _ensure_scripts_on_path()
        import kit_common

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) --adopt 反推已安装插件并保护本地改动（lint.py / Part A / 无标记 TOOLS.md）
            leg = tmp_dir / "adopt_proj"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(leg), "--name", "adopt_proj", "--plugins", "sci-compute,report-cn"]).returncode,
                0,
            )
            (leg / "ai_docs" / ".kit-manifest.json").unlink()
            ad_clean = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg), "--adopt"])
            self.assertEqual(ad_clean.returncode, 0, msg=ad_clean.stdout + ad_clean.stderr)
            ad_m = json.loads((leg / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertIn("sci-compute", ad_m["plugins"])
            self.assertIn("report-cn", ad_m["plugins"])
            self.assertEqual(_run([sys.executable, str(leg / "ai_src" / "lint.py")]).returncode, 0)

            leg2 = tmp_dir / "adopt_mod"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(leg2), "--name", "adopt_mod", "--plugins", "none"]).returncode,
                0,
            )
            (leg2 / "ai_docs" / ".kit-manifest.json").unlink()
            (leg2 / "ai_src" / "lint.py").write_text((leg2 / "ai_src" / "lint.py").read_text(encoding="utf-8") + "\n# legacy edit\n", encoding="utf-8")
            (leg2 / "AGENTS.md").write_text((leg2 / "AGENTS.md").read_text(encoding="utf-8").replace("小步修改", "存量定制步骤"), encoding="utf-8")
            (leg2 / "ai_src" / "TOOLS.md").write_text("# 工具索引\n\n| 自定义 | `my_custom.py` | 存量脚本 | `python ai_src/my_custom.py` |\n", encoding="utf-8")

            ad_mod = _run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg2), "--adopt"])
            self.assertEqual(ad_mod.returncode, 2, msg=ad_mod.stdout + ad_mod.stderr)
            self.assertTrue((leg2 / "ai_src" / "lint.py.new").is_file())
            self.assertTrue((leg2 / "AGENTS.md.part-a.new").is_file())
            self.assertTrue((leg2 / "ai_src" / "TOOLS.md.new").is_file())
            self.assertIn("存量定制步骤", (leg2 / "AGENTS.md").read_text(encoding="utf-8"))

            # Part A 冲突 --resolve 后 governance 通过
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg2), "--resolve"]).returncode, 0)
            m_res = json.loads((leg2 / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_res["part_a"]["override"], "manual-resolve")
            self.assertEqual(_run([sys.executable, str(leg2 / "ai_src" / "lint.py"), "--only", "governance"]).returncode, 0)

            # 2) --devcontainer 生成（create + upgrade）且 --bridges all 不自动生成
            br_proj = tmp_dir / "bridges_only"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(br_proj), "--name", "t_br", "--bridges", "all", "--plugins", "none"]).returncode,
                0,
            )
            self.assertFalse((br_proj / ".devcontainer" / "devcontainer.json").exists())

            dc_proj = tmp_dir / "dc_create"
            self.assertEqual(
                _run([sys.executable, str(CREATE_SCRIPT), "--dest", str(dc_proj), "--name", "t_dc", "--title", "开发容器", "--devcontainer", "--plugins", "none"]).returncode,
                0,
            )
            dc_json = json.loads((dc_proj / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
            self.assertEqual(dc_json["name"], "开发容器")
            self.assertEqual(dc_json["dockerComposeFile"], ["../.docker/compose.yml"])
            self.assertEqual(dc_json["service"], "box")
            self.assertEqual(dc_json["workspaceFolder"], "/workspace")

            # 3) 自说明 .docker/.env 就地更新（完整保留顶部说明/自定义注释/用户键值）+ 卸载不删文件 + 新克隆 --sync-plugins 自动重建
            env_proj = tmp_dir / "env_inplace_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(env_proj), "--name", "env_inplace_proj", "--plugins", "none"]).returncode,
                0,
            )
            env_fp = env_proj / ".docker" / ".env"
            self.assertTrue(env_fp.is_file())
            orig_env_txt = env_fp.read_text(encoding="utf-8")
            self.assertIn("# --- 人类配置区", orig_env_txt)
            self.assertIn("# --- 脚本自动维护区", orig_env_txt)

            # 模拟人类在 .docker/.env 中加入自定义注释与自定义键值
            custom_block = "# 人类自定义备注：请勿覆盖\nMY_CUSTOM_KEY=keep_me\n"
            env_fp.write_text(
                orig_env_txt.replace("# --- 脚本自动维护区", custom_block + "# --- 脚本自动维护区", 1),
                encoding="utf-8",
                newline="\n",
            )

            # 添加 report-cn -> 写入 HOST_FONTS_DIR（若宿主机存在字体目录）且保留全部注释与 MY_CUSTOM_KEY
            self.assertEqual(_awkit(["plugin", "add", "report-cn", "--dest", str(env_proj)]).returncode, 0)
            after_add_txt = env_fp.read_text(encoding="utf-8")
            self.assertIn("# 人类自定义备注：请勿覆盖", after_add_txt)
            self.assertIn("MY_CUSTOM_KEY=keep_me", after_add_txt)
            self.assertIn("# --- 人类配置区", after_add_txt)
            if kit_common.detect_host_fonts_dir():
                self.assertIn("HOST_FONTS_DIR=", after_add_txt)

            # 卸载 report-cn -> 不删除 .docker/.env，仅就地移除 HOST_FONTS_DIR= 行并完整保留注释与自定义键
            self.assertEqual(_awkit(["plugin", "remove", "report-cn", "--dest", str(env_proj)]).returncode, 0)
            self.assertTrue(env_fp.is_file(), "卸载 report-cn 不得删除 .docker/.env")
            after_rm_txt = env_fp.read_text(encoding="utf-8")
            self.assertNotIn("\nHOST_FONTS_DIR=", "\n" + after_rm_txt)
            self.assertIn("# 人类自定义备注：请勿覆盖", after_rm_txt)
            self.assertIn("MY_CUSTOM_KEY=keep_me", after_rm_txt)
            self.assertIn("# --- 人类配置区", after_rm_txt)

            # 升级与 lint.py --sync-plugins 同样保留全部注释与自定义键
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(env_proj)]).returncode, 0)
            self.assertEqual(_run([sys.executable, str(env_proj / "ai_src" / "lint.py"), "--sync-plugins"], cwd=env_proj).returncode, 0)
            after_sync_txt = env_fp.read_text(encoding="utf-8")
            self.assertIn("# 人类自定义备注：请勿覆盖", after_sync_txt)
            self.assertIn("MY_CUSTOM_KEY=keep_me", after_sync_txt)
            self.assertFalse((env_proj / ".env").exists())

            # 模拟新克隆（删除 gitignored .docker/.env）后运行 lint.py --sync-plugins -> 自动重建自说明 .docker/.env
            env_fp.unlink()
            self.assertFalse(env_fp.exists())
            self.assertEqual(_run([sys.executable, str(env_proj / "ai_src" / "lint.py"), "--sync-plugins"], cwd=env_proj).returncode, 0)
            self.assertTrue(env_fp.is_file())
            regen_txt = env_fp.read_text(encoding="utf-8")
            self.assertIn("DOCKER_TARGET", regen_txt)
            self.assertIn("# --- 人类配置区", regen_txt)
            self.assertIn("# --- 脚本自动维护区", regen_txt)

            # 升级也保留带 HOST_FONTS_DIR 的 report-cn 项目自定义 .docker/.env
            (leg / ".docker" / ".env").write_text(
                "# 自定义保留注释\nHOST_FONTS_DIR=/custom/user/fonts\nHOST_UID=2345\nHOST_GID=2345\nMY_CUSTOM_OPT=keep_me\n",
                encoding="utf-8",
            )
            self.assertEqual(_run([sys.executable, str(UPGRADE_SCRIPT), "--dest", str(leg)]).returncode, 0)
            env_map = kit_common.read_docker_env(leg)
            self.assertEqual(env_map.get("HOST_FONTS_DIR"), "/custom/user/fonts")
            self.assertEqual(env_map.get("HOST_UID"), "2345")
            self.assertEqual(env_map.get("MY_CUSTOM_OPT"), "keep_me")
            self.assertIn("# 自定义保留注释", (leg / ".docker" / ".env").read_text(encoding="utf-8"))
            self.assertFalse((leg / ".env").exists())

            # _plugin_runtime.sync_plugins 仅设 HOST_UID 时绝不覆盖已有 HOST_UID，仅补全缺失 HOST_GID
            rt = kit_common.get_plugin_runtime()
            (env_proj / ".docker" / ".env").write_text("HOST_UID=2025\n", encoding="utf-8")
            with mock.patch.object(rt, "detect_host_uid_gid", return_value=(1000, 1000)):
                rt.sync_plugins(env_proj)
            partial_env = kit_common.read_docker_env(env_proj)
            self.assertEqual(partial_env.get("HOST_UID"), "2025")
            self.assertEqual(partial_env.get("HOST_GID"), "1000")

    def test_awkit_cli_and_pyproject(self) -> None:
        tpl_ver, _ = _tpl_version_and_series()

        # 1) pyproject.toml 唯一版本真源、零依赖与标准 wheel 打包配置校验
        pp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pp["build-system"]["build-backend"], "hatchling.build")
        self.assertEqual(pp["project"]["name"], "agent-workspace-kit")
        self.assertEqual(pp["project"]["version"], tpl_ver)
        self.assertEqual(pp["project"]["license"], "MIT")
        self.assertEqual(pp["project"]["requires-python"], ">=3.11")
        self.assertEqual(pp["project"]["dependencies"], [])
        self.assertEqual(pp["project"]["scripts"]["awkit"], "awkit.cli:main")
        self.assertEqual(pp["project"]["scripts"]["agent-workspace-kit"], "awkit.cli:main")
        self.assertTrue((REPO_ROOT / "LICENSE").is_file())
        wheel_cfg = pp["tool"]["hatch"]["build"]["targets"]["wheel"]
        self.assertEqual(wheel_cfg["packages"], ["awkit"])
        self.assertEqual(wheel_cfg["force-include"]["template"], "awkit/_bundled/template")
        self.assertEqual(wheel_cfg["force-include"]["plugins"], "awkit/_bundled/plugins")

        # 1b) 双模式路径解析与 wheel 安装态 importlib.metadata 版本回退校验
        _ensure_scripts_on_path()
        from scripts.kit import common as pkg_common

        with tempfile.TemporaryDirectory() as pkg_tmp:
            fake_pkg = Path(pkg_tmp) / "site-packages" / "awkit"
            (fake_pkg / "_bundled" / "template").mkdir(parents=True)
            (fake_pkg / "_bundled" / "plugins").mkdir(parents=True)
            r_root, r_tpl, r_plug = pkg_common._resolve_kit_roots(fake_pkg)
            self.assertEqual(r_root, (fake_pkg / "_bundled").resolve())
            self.assertEqual(r_tpl, (fake_pkg / "_bundled" / "template").resolve())
            self.assertEqual(r_plug, (fake_pkg / "_bundled" / "plugins").resolve())

            with (
                mock.patch.object(pkg_common, "REPO_ROOT", fake_pkg / "_bundled"),
                mock.patch.object(pkg_common.importlib.metadata, "version", return_value="9.8.7"),
            ):
                self.assertEqual(pkg_common.parse_kit_version(), "9.8.7")

        # 2) --version 与 plugin list
        ver_res = _awkit(["--version"])
        self.assertEqual(ver_res.returncode, 0, msg=ver_res.stdout + ver_res.stderr)
        self.assertIn(f"v{tpl_ver}", ver_res.stdout)

        plist_res = _awkit(["plugin", "list", "--json"])
        self.assertEqual(plist_res.returncode, 0, msg=plist_res.stdout + plist_res.stderr)
        p_data = json.loads(plist_res.stdout)
        self.assertEqual(p_data["baseline_version"], tpl_ver)
        self.assertEqual(
            {p["id"] for p in p_data["builtin"]},
            {"agent-hooks", "changelog", "remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"},
        )

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            ws.mkdir()

            # 3) awkit init / plugin add / check / upgrade
            p_ok = ws / "proj_ok"
            self.assertEqual(_awkit(["init", "--dest", str(p_ok), "--name", "proj_ok", "--plugins", "agent-hooks"]).returncode, 0)
            self.assertEqual(_awkit(["check"], cwd=p_ok).returncode, 0)
            self.assertEqual(_awkit(["plugin", "add", "changelog"], cwd=p_ok).returncode, 0)
            self.assertTrue((p_ok / "ai_plugins" / "changelog" / "scripts" / "log_tool.py").is_file())
            self.assertEqual(_awkit(["check"], cwd=p_ok).returncode, 0)

            # 4) awkit scan 覆盖 3 种同步状态并跳过 legacy/template 目录
            p_oos = ws / "proj_oos"
            self.assertEqual(_awkit(["init", "--dest", str(p_oos), "--name", "proj_oos", "--plugins", "none"]).returncode, 0)
            m_oos_p = p_oos / "ai_docs" / ".kit-manifest.json"
            m_oos = json.loads(m_oos_p.read_text(encoding="utf-8"))
            m_oos["kit_version"] = "0.0.1"
            m_oos_p.write_text(json.dumps(m_oos, ensure_ascii=False, indent=2), encoding="utf-8")

            p_pm = ws / "proj_pm"
            self.assertEqual(_awkit(["init", "--dest", str(p_pm), "--name", "proj_pm", "--plugins", "none"]).returncode, 0)
            (p_pm / "ai_src" / "lint.py").write_text((p_pm / "ai_src" / "lint.py").read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
            self.assertEqual(_awkit(["upgrade", "--dest", str(p_pm)]).returncode, 2)

            skip_p = ws / "legacy" / "ignored_proj" / "ai_docs"
            skip_p.mkdir(parents=True)
            (skip_p / ".kit-manifest.json").write_text("{}", encoding="utf-8")

            scan_res = _awkit(["scan", str(ws), "--json"])
            self.assertEqual(scan_res.returncode, 0, msg=scan_res.stdout + scan_res.stderr)
            s_data = json.loads(scan_res.stdout)
            self.assertEqual(s_data["count"], 3, msg=s_data)
            self.assertEqual(s_data["summary"], {"ok": 1, "out_of_sync": 1, "pending_merge": 1})

            # 5) awkit doctor（含 plugins 契约/同步检查 + git hook + 异常阻断）
            self.assertEqual(_run(["git", "init"], cwd=p_ok).returncode, 0)
            self.assertEqual(_run([sys.executable, str(p_ok / "ai_src" / "lint.py"), "--install-hook"], cwd=p_ok).returncode, 0)

            doc_ok_res = _awkit(["doctor", "--json"], cwd=p_ok)
            self.assertEqual(doc_ok_res.returncode, 0, msg=doc_ok_res.stdout + doc_ok_res.stderr)
            doc_ok = json.loads(doc_ok_res.stdout)
            self.assertTrue(doc_ok["ok"])
            self.assertEqual(doc_ok["checks"]["manifest"]["status"], "ok", msg=doc_ok)
            self.assertEqual(doc_ok["checks"]["plugins"]["status"], "ok", msg=doc_ok)
            self.assertEqual(doc_ok["checks"]["governance"]["status"], "ok", msg=doc_ok)
            self.assertTrue(doc_ok["checks"]["git"]["pre_commit_hook"])

            # 删除技能薄桩后 doctor 必须检测到 plugins 不同步并返回 1；plugin sync 修复后恢复 0
            (p_ok / ".agents" / "skills" / "changelog" / "SKILL.md").unlink()
            doc_unsync = _awkit(["doctor", "--dest", str(p_ok), "--json"])
            self.assertEqual(doc_unsync.returncode, 1)
            self.assertEqual(json.loads(doc_unsync.stdout)["checks"]["plugins"]["status"], "fail")

            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(p_ok)]).returncode, 0)
            self.assertEqual(_awkit(["doctor", "--dest", str(p_ok)]).returncode, 0)

            # 6) awkit doctor 适配 DOCKER_TARGET=remote-ssh（不误报本机缺 docker，校验远程配置完整性）与本地缺基础镜像提醒
            (p_ok / ".docker" / ".env").write_text(
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\nREMOTE_PROJECT_DIR=/data/p\n",
                encoding="utf-8",
            )
            doc_rem_res = _awkit(["doctor", "--dest", str(p_ok), "--json"])
            self.assertEqual(doc_rem_res.returncode, 0, msg=doc_rem_res.stdout + doc_rem_res.stderr)
            doc_rem = json.loads(doc_rem_res.stdout)
            self.assertEqual(doc_rem["checks"]["docker"]["mode"], "remote-ssh")
            self.assertEqual(doc_rem["checks"]["env"]["docker_target"], "remote-ssh")
            self.assertFalse(any("docker CLI" in w for w in doc_rem["warnings"]), msg=doc_rem["warnings"])

            (p_ok / ".docker" / ".env").write_text("DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\n", encoding="utf-8")
            doc_rem_inc = json.loads(_awkit(["doctor", "--dest", str(p_ok), "--json"]).stdout)
            self.assertTrue(any("REMOTE_PROJECT_DIR" in w for w in doc_rem_inc["warnings"]), msg=doc_rem_inc["warnings"])

            # 验证 local 模式本地基础镜像与插件基础镜像未构建时的按序构建提醒（无并发 --profile base build 竞态）
            _ensure_scripts_on_path()
            from scripts.kit import cli as kit_cli

            _, series = _tpl_version_and_series()
            base_img = f"common-ai-base:{series}"
            report_img = f"common-ai-report:{series}"

            (p_ok / ".docker" / ".env").write_text("DOCKER_TARGET=local\n", encoding="utf-8")
            fake_compose_ver = mock.Mock(returncode=0, stdout="2.29.0\n")
            with (
                mock.patch.object(kit_cli.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(kit_cli.subprocess, "run", return_value=fake_compose_ver),
                mock.patch.object(kit_cli, "_docker_daemon_ready", return_value=True),
                mock.patch.object(kit_cli, "_docker_image_present", return_value=False),
            ):
                dk = kit_cli._doctor_check_docker(p_ok)
                self.assertEqual(dk["status"], "warn")
                self.assertTrue(any("build base-image" in w for w in dk["warnings"]), msg=dk["warnings"])

            # 安装 report-cn 后：缺失双镜像时必须输出顺序 build base-image && build report-base；仅缺插件镜像时仅提示 build report-base
            self.assertEqual(_awkit(["plugin", "add", "report-cn", "--dest", str(p_ok)]).returncode, 0)
            with (
                mock.patch.object(kit_cli.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(kit_cli.subprocess, "run", return_value=fake_compose_ver),
                mock.patch.object(kit_cli, "_docker_daemon_ready", return_value=True),
                mock.patch.object(kit_cli, "_docker_image_present", return_value=False),
            ):
                dk_both = kit_cli._doctor_check_docker(p_ok)
                self.assertEqual(dk_both["status"], "warn")
                self.assertIn(base_img, dk_both["missing_images"])
                self.assertIn(report_img, dk_both["missing_images"])
                self.assertTrue(
                    any(
                        "docker compose -f .docker/compose.yml --profile base build base-image && "
                        "docker compose -f .docker/compose.yml --profile base build report-base" in w
                        for w in dk_both["warnings"]
                    ),
                    msg=dk_both["warnings"],
                )
                self.assertTrue(
                    all(not re.search(r"--profile\s+base\s+build(?:\s*`|\s*$)", w) for w in dk_both["warnings"]),
                    msg=dk_both["warnings"],
                )

            with (
                mock.patch.object(kit_cli.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(kit_cli.subprocess, "run", return_value=fake_compose_ver),
                mock.patch.object(kit_cli, "_docker_daemon_ready", return_value=True),
                mock.patch.object(kit_cli, "_docker_image_present", side_effect=lambda _bin, img: img == base_img),
            ):
                dk_plug_only = kit_cli._doctor_check_docker(p_ok)
                self.assertEqual(dk_plug_only["status"], "warn")
                self.assertEqual(dk_plug_only["missing_images"], [report_img])
                self.assertTrue(
                    any("docker compose -f .docker/compose.yml --profile base build report-base" in w for w in dk_plug_only["warnings"]),
                    msg=dk_plug_only["warnings"],
                )
                self.assertFalse(
                    any("build base-image" in w for w in dk_plug_only["warnings"]),
                    msg=dk_plug_only["warnings"],
                )

            with (
                mock.patch.object(kit_cli.shutil, "which", return_value="/usr/bin/docker"),
                mock.patch.object(kit_cli.subprocess, "run", return_value=fake_compose_ver),
                mock.patch.object(kit_cli, "_docker_daemon_ready", return_value=True),
                mock.patch.object(kit_cli, "_docker_image_present", return_value=True),
            ):
                dk_all_ok = kit_cli._doctor_check_docker(p_ok)
                self.assertEqual(dk_all_ok["status"], "ok")
                self.assertEqual(dk_all_ok["warnings"], [])

            # 7) [M1] awkit plugin add ./ai_plugins/<id> --dest . --force 原地自覆盖须清晰拒绝且不删除插件目录
            from scripts.kit import plugins as kit_plugins

            cl_dir = p_ok / "ai_plugins" / "changelog"
            cl_sentinel = cl_dir / "keep_sentinel.txt"
            cl_sentinel.write_text("must-survive\n", encoding="utf-8")
            try:
                with self.assertRaises(ValueError) as same_dir_cm:
                    kit_plugins.install_plugin(p_ok, str(cl_dir), force=True)
                self.assertIn("awkit plugin sync", str(same_dir_cm.exception))
                self.assertTrue(cl_sentinel.is_file())

                self_add = _awkit(["plugin", "add", "./ai_plugins/changelog", "--dest", ".", "--force"], cwd=p_ok)
                self.assertEqual(self_add.returncode, 1, msg=self_add.stdout + self_add.stderr)
                self.assertIn("awkit plugin sync", self_add.stderr)
                self.assertNotIn("Traceback", self_add.stderr)
                self.assertTrue((cl_dir / "plugin.json").is_file())
                self.assertEqual(cl_sentinel.read_text(encoding="utf-8"), "must-survive\n")
            finally:
                cl_sentinel.unlink(missing_ok=True)

            # 8) [H3] 损坏的 ai_plugins/broken/plugin.json 不得导致 doctor / plugin list / discover_project_plugins 崩溃
            broken_dir = p_ok / "ai_plugins" / "broken"
            broken_dir.mkdir(parents=True, exist_ok=True)
            try:
                for bad_json in ("{malformed json", "[1, 2, 3]\n"):
                    (broken_dir / "plugin.json").write_text(bad_json, encoding="utf-8")
                    discovered = kit_plugins.discover_project_plugins(p_ok)
                    self.assertIsInstance(discovered, dict)
                    self.assertNotIn("broken", discovered)

                    plist_bad = _awkit(["plugin", "list", "--dest", str(p_ok), "--json"])
                    self.assertEqual(plist_bad.returncode, 0, msg=plist_bad.stdout + plist_bad.stderr)
                    self.assertNotIn("Traceback", plist_bad.stderr)
                    self.assertIsInstance(json.loads(plist_bad.stdout)["installed"], list)

                    plist_txt = _awkit(["plugin", "list", "--dest", str(p_ok)])
                    self.assertEqual(plist_txt.returncode, 0, msg=plist_txt.stdout + plist_txt.stderr)
                    self.assertNotIn("Traceback", plist_txt.stderr)

                    doc_bad = _awkit(["doctor", "--dest", str(p_ok), "--json"])
                    self.assertEqual(doc_bad.returncode, 1, msg=doc_bad.stdout + doc_bad.stderr)
                    self.assertNotIn("Traceback", doc_bad.stderr)
                    doc_bad_obj = json.loads(doc_bad.stdout)
                    self.assertFalse(doc_bad_obj["ok"])
                    self.assertEqual(doc_bad_obj["checks"]["plugins"]["status"], "fail")
                    self.assertTrue(
                        any("broken" in e for e in doc_bad_obj["checks"]["plugins"]["issues"]),
                        msg=doc_bad_obj["checks"]["plugins"],
                    )
            finally:
                shutil.rmtree(broken_dir, ignore_errors=True)

    def test_upgrade_legacy_dockerfile_and_generic_plugin_creator(self) -> None:
        _ensure_scripts_on_path()
        from scripts.kit import creator as kit_creator

        tpl_ver, img_major = _tpl_version_and_series()
        base_img = f"common-ai-base:{img_major}"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 旧版硬编码 FROM common-ai-base:<series>（即使同 tag）及旧 tag 在 awkit upgrade 时必须迁移为 ARG BASE_IMAGE + FROM ${BASE_IMAGE}
            leg_proj = tmp_dir / "leg_df_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(leg_proj), "--name", "leg_df_proj", "--plugins", "none"]).returncode,
                0,
            )
            df_p = leg_proj / ".docker" / "Dockerfile"
            orig_df = df_p.read_text(encoding="utf-8")
            legacy_same_tag = orig_df.replace(f"ARG BASE_IMAGE={base_img}\nFROM ${{BASE_IMAGE}}", f"FROM {base_img}", 1)
            self.assertNotIn("ARG BASE_IMAGE=", legacy_same_tag)
            df_p.write_text(legacy_same_tag, encoding="utf-8", newline="\n")
            snap_leg = _snapshot_tree(leg_proj)

            chk_leg = _awkit(["upgrade", "--dest", str(leg_proj), "--check"])
            self.assertEqual(chk_leg.returncode, 1, msg=chk_leg.stdout + chk_leg.stderr)
            self.assertEqual(_snapshot_tree(leg_proj), snap_leg)

            diff_leg = _awkit(["upgrade", "--dest", str(leg_proj), "--diff"])
            self.assertEqual(diff_leg.returncode, 0, msg=diff_leg.stdout + diff_leg.stderr)
            self.assertIn(f"-FROM {base_img}", diff_leg.stdout)
            self.assertIn(f"+ARG BASE_IMAGE={base_img}", diff_leg.stdout)
            self.assertIn("+FROM ${BASE_IMAGE}", diff_leg.stdout)
            self.assertEqual(_snapshot_tree(leg_proj), snap_leg)

            up_leg = _awkit(["upgrade", "--dest", str(leg_proj)])
            self.assertEqual(up_leg.returncode, 0, msg=up_leg.stdout + up_leg.stderr)
            migrated_df = df_p.read_text(encoding="utf-8")
            self.assertIn(f"ARG BASE_IMAGE={base_img}\nFROM ${{BASE_IMAGE}}", migrated_df)
            self.assertNotIn(f"FROM {base_img}", migrated_df)
            self.assertEqual(_awkit(["upgrade", "--dest", str(leg_proj), "--check"]).returncode, 0)

            # 旧版本号硬编码 FROM common-ai-base:0.5 同样迁移
            df_p.write_text(orig_df.replace(f"ARG BASE_IMAGE={base_img}\nFROM ${{BASE_IMAGE}}", "FROM common-ai-base:0.5", 1), encoding="utf-8", newline="\n")
            self.assertEqual(_awkit(["upgrade", "--dest", str(leg_proj)]).returncode, 0)
            self.assertIn(f"ARG BASE_IMAGE={base_img}\nFROM ${{BASE_IMAGE}}", df_p.read_text(encoding="utf-8"))

            # 1b) 旧版 AGENTS.md 文首含 `｜基础镜像：`common-ai-base:0.6`` 时，升级须平滑剥离镜像后缀且不触发 Part A / sec0 冲突
            leg_agents_p = leg_proj / "AGENTS.md"
            leg_agents_orig = leg_agents_p.read_text(encoding="utf-8")
            leg_agents_old_hdr = leg_agents_orig.replace(
                f"> **模板基线** 🔒：`v{tpl_ver}`",
                f"> **模板基线** 🔒：`v{tpl_ver}`｜基础镜像：`common-ai-base:0.6`",
                1,
            )
            self.assertIn("common-ai-base:0.6", leg_agents_old_hdr)
            leg_agents_p.write_text(leg_agents_old_hdr, encoding="utf-8", newline="\n")
            self.assertEqual(_awkit(["upgrade", "--dest", str(leg_proj), "--check"]).returncode, 1)
            up_hdr = _awkit(["upgrade", "--dest", str(leg_proj)])
            self.assertEqual(up_hdr.returncode, 0, msg=up_hdr.stdout + up_hdr.stderr)
            self.assertFalse((leg_proj / "AGENTS.md.part-a.new").exists())
            migrated_agents = leg_agents_p.read_text(encoding="utf-8")
            self.assertIn(f"> **模板基线** 🔒：`v{tpl_ver}`\n", migrated_agents)
            self.assertNotIn("common-ai-", migrated_agents)
            self.assertEqual(_run([sys.executable, str(leg_proj / "ai_src" / "lint.py"), "--only", "governance"], cwd=leg_proj).returncode, 0)
            self.assertEqual(_awkit(["upgrade", "--dest", str(leg_proj), "--check"]).returncode, 0)

            # 2) creator.py 通用支持第三方插件 base_image + compose_file（不硬编码 report-cn / report-base）
            creator_src = (REPO_ROOT / "awkit" / "creator.py").read_text(encoding="utf-8")
            self.assertNotIn("report-base", creator_src)
            self.assertNotIn("common-ai-report", creator_src)

            cuda_plug = tmp_dir / "cuda-ml"
            cuda_plug.mkdir()
            (cuda_plug / "SKILL.md").write_text("---\nname: cuda-ml\ndescription: cuda stack\n---\n# cuda-ml\n", encoding="utf-8")
            (cuda_plug / "compose.plugin.yml").write_text(
                "services:\n"
                "  cuda-base:\n"
                f"    image: common-ai-cuda:{img_major}\n"
                '    profiles: ["base"]\n'
                "    build:\n"
                "      context: ./docker\n"
                "      dockerfile: Dockerfile.cuda\n",
                encoding="utf-8",
            )
            (cuda_plug / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "cuda-ml",
                        "name": "CUDA ML",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "generic third-party base_image plugin",
                        "activation": {"when": "运行 CUDA 算子时激活。", "skill": "SKILL.md"},
                        "contributions": {
                            "docker": {
                                "base_image": f"common-ai-cuda:{img_major}",
                                "compose_file": "compose.plugin.yml",
                                "needs_host_fonts": False,
                            }
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            dry_cuda = tmp_dir / "cuda_dry"
            dry_buf = io.StringIO()
            with contextlib.redirect_stdout(dry_buf):
                dry_rc = kit_creator.main(
                    ["--dest", str(dry_cuda), "--name", "cuda_dry", "--plugins", str(cuda_plug), "--dry-run"],
                    configure_io=False,
                )
            self.assertEqual(dry_rc, 0)
            self.assertFalse(dry_cuda.exists())
            self.assertIn(f"box 镜像 common-ai-cuda:{img_major}", dry_buf.getvalue())

            cuda_proj = tmp_dir / "cuda_proj"
            out_both_miss = io.StringIO()
            with (
                mock.patch.object(kit_creator, "_docker_image_exists", return_value=False),
                contextlib.redirect_stdout(out_both_miss),
            ):
                rc_cuda = kit_creator.main(
                    ["--dest", str(cuda_proj), "--name", "cuda_proj", "--plugins", str(cuda_plug)],
                    configure_io=False,
                )
            self.assertEqual(rc_cuda, 0, msg=out_both_miss.getvalue())
            self.assertIn(
                "docker compose -f .docker/compose.yml --profile base build base-image && "
                "docker compose -f .docker/compose.yml --profile base build cuda-base",
                out_both_miss.getvalue(),
            )
            cuda_compose = (cuda_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("../ai_plugins/cuda-ml/compose.plugin.yml", cuda_compose)
            self.assertIn(f"BASE_IMAGE: common-ai-cuda:{img_major}", cuda_compose)
            self.assertIn(f"common-ai-cuda:{img_major}", (cuda_proj / "ai_docs" / "decisions.md").read_text(encoding="utf-8"))
            cuda_agents = (cuda_proj / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"> **模板基线** 🔒：`v{tpl_ver}`\n", cuda_agents)
            self.assertNotIn("common-ai-", cuda_agents)
            gov_cuda = json.loads(_run([sys.executable, str(cuda_proj / "ai_src" / "lint.py"), "--only", "governance", "--json"], cwd=cuda_proj).stdout)
            self.assertTrue(gov_cuda["ok"], msg=gov_cuda)
            self.assertEqual(gov_cuda["warnings"], [], msg=gov_cuda)

            # 本机已有底座基础镜像但缺第三方插件镜像时，仅提示 build cuda-base
            cuda_proj2 = tmp_dir / "cuda_proj2"
            out_plug_miss = io.StringIO()
            with (
                mock.patch.object(kit_creator, "_docker_image_exists", side_effect=lambda img: img == base_img),
                contextlib.redirect_stdout(out_plug_miss),
            ):
                rc_cuda2 = kit_creator.main(
                    ["--dest", str(cuda_proj2), "--name", "cuda_proj2", "--plugins", str(cuda_plug)],
                    configure_io=False,
                )
            self.assertEqual(rc_cuda2, 0, msg=out_plug_miss.getvalue())
            self.assertIn("docker compose -f .docker/compose.yml --profile base build cuda-base", out_plug_miss.getvalue())
            self.assertNotIn("build base-image", out_plug_miss.getvalue())

            # 仅声明外部预构建 base_image（无 compose_file）时提示构建或拉取该镜像
            ext_img_plug = tmp_dir / "ext-img"
            ext_img_plug.mkdir()
            (ext_img_plug / "SKILL.md").write_text("---\nname: ext-img\ndescription: external image\n---\n# ext-img\n", encoding="utf-8")
            (ext_img_plug / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "ext-img",
                        "name": "External Base",
                        "version": "1.0.0",
                        "requires_kit": ">=0.1.0",
                        "description": "external base_image without compose_file",
                        "activation": {"when": "测试外部镜像时激活。", "skill": "SKILL.md"},
                        "contributions": {"docker": {"base_image": "ghcr.io/demo/custom-base:1.0"}},
                    }
                ),
                encoding="utf-8",
            )
            ext_proj = tmp_dir / "ext_proj"
            out_ext = io.StringIO()
            with (
                mock.patch.object(kit_creator, "_docker_image_exists", return_value=False),
                contextlib.redirect_stdout(out_ext),
            ):
                rc_ext = kit_creator.main(
                    ["--dest", str(ext_proj), "--name", "ext_proj", "--plugins", str(ext_img_plug)],
                    configure_io=False,
                )
            self.assertEqual(rc_ext, 0, msg=out_ext.getvalue())
            self.assertIn("先构建或拉取插件所需基础镜像 `ghcr.io/demo/custom-base:1.0`", out_ext.getvalue())

    def test_upgrade_bom_step10_rollback_and_compose_conflict_from(self) -> None:
        _, series = _tpl_version_and_series()
        base_img = f"common-ai-base:{series}"
        report_img = f"common-ai-report:{series}"

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "edge_up_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "edge_up_proj", "--plugins", "report-cn"]).returncode,
                0,
            )

            # 1) [M4] AGENTS.md 带 UTF-8 BOM 不得在 upgrader.py 中误报 Part A 冲突，也不得在 check_governance.py 中误报 0. 阅读须知 失败
            agents_p = proj / "AGENTS.md"
            agents_p.write_bytes(b"\xef\xbb\xbf" + agents_p.read_bytes().lstrip(b"\xef\xbb\xbf"))
            gov_bom = _run([sys.executable, str(proj / "ai_src" / "lint.py"), "--only", "governance", "--json"], cwd=proj)
            self.assertEqual(gov_bom.returncode, 0, msg=gov_bom.stdout + gov_bom.stderr)
            self.assertTrue(json.loads(gov_bom.stdout)["ok"])
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj), "--check"]).returncode, 0)
            up_bom = _awkit(["upgrade", "--dest", str(proj)])
            self.assertEqual(up_bom.returncode, 0, msg=up_bom.stdout + up_bom.stderr)
            self.assertFalse((proj / "AGENTS.md.part-a.new").exists())

            # 2) [L2] .docker/compose.yml 存在本地冲突时，旧版 FROM common-ai-report:<series> 须在升级中保留（不得降级回 common-ai-base:<series>）
            df_p = proj / ".docker" / "Dockerfile"
            orig_df = df_p.read_text(encoding="utf-8")
            df_p.write_text(
                orig_df.replace(f"ARG BASE_IMAGE={base_img}\nFROM ${{BASE_IMAGE}}", f"FROM {report_img}", 1),
                encoding="utf-8",
                newline="\n",
            )
            compose_p = proj / ".docker" / "compose.yml"
            orig_compose = compose_p.read_text(encoding="utf-8")
            compose_p.write_text(orig_compose + "\n# local-compose-customization\n", encoding="utf-8", newline="\n")

            up_l2 = _awkit(["upgrade", "--dest", str(proj)])
            self.assertEqual(up_l2.returncode, 2, msg=up_l2.stdout + up_l2.stderr)
            self.assertTrue((proj / ".docker" / "compose.yml.new").is_file())
            df_after_l2 = df_p.read_text(encoding="utf-8")
            self.assertIn(f"ARG BASE_IMAGE={report_img}\nFROM ${{BASE_IMAGE}}", df_after_l2)
            self.assertNotIn(f"ARG BASE_IMAGE={base_img}", df_after_l2)

            # 再次运行 upgrade（compose 仍冲突）：已迁移的 ARG BASE_IMAGE=common-ai-report:<series> 仍不得被降级
            self.assertEqual(_awkit(["upgrade", "--dest", str(proj)]).returncode, 2)
            self.assertIn(f"ARG BASE_IMAGE={report_img}\nFROM ${{BASE_IMAGE}}", df_p.read_text(encoding="utf-8"))

            # 3) [M2] --resolve 导致 Step 10 sync_project_plugins() 仍有错误（如缺失 # KIT:BOX-BASE-IMAGE 标记）时，须失败并完整回滚（退出码 1，不得假成功返回 0）
            broken_compose = re.sub(
                r"^[ \t]*# KIT:BOX-BASE-IMAGE (?:BEGIN|END)\r?\n?",
                "",
                orig_compose,
                flags=re.MULTILINE,
            )
            compose_p.write_text(broken_compose, encoding="utf-8", newline="\n")
            up_pend = _awkit(["upgrade", "--dest", str(proj)])
            self.assertEqual(up_pend.returncode, 2, msg=up_pend.stdout + up_pend.stderr)
            snap_before_resolve = _snapshot_tree(proj)

            res_fail = _awkit(["upgrade", "--dest", str(proj), "--resolve"])
            self.assertEqual(res_fail.returncode, 1, msg=res_fail.stdout + res_fail.stderr)
            self.assertIn("已自动回滚变更", res_fail.stderr)
            self.assertIn("KIT:BOX-BASE-IMAGE", res_fail.stderr)
            self.assertEqual(_snapshot_tree(proj), snap_before_resolve)
            manifest_after = json.loads((proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest_after["upgrade_status"], "pending_merge")

    def test_no_docker_host_mode_and_upgrade_to_docker_e2e(self) -> None:
        _, img_major = _tpl_version_and_series()
        base_img = f"common-ai-base:{img_major}"
        report_img = f"common-ai-report:{img_major}"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 0) 默认 awkit init 仍启用 Docker（docker=True、生成 .docker/compose.yml）
            def_proj = tmp_dir / "default_docker_proj"
            def_res = _awkit(["init", "--dest", str(def_proj), "--name", "default_docker_proj"])
            self.assertEqual(def_res.returncode, 0, msg=def_res.stdout + def_res.stderr)
            self.assertTrue((def_proj / ".docker" / "compose.yml").is_file())
            def_manifest = json.loads((def_proj / "ai_docs" / ".kit-manifest.json").read_text(encoding="utf-8"))
            self.assertIs(def_manifest["docker"], True)
            self.assertEqual(def_manifest["project"]["base_image"], base_img)

            # a) awkit init --no-docker --devcontainer 快速失败
            bad_dc = tmp_dir / "bad_no_docker_dc"
            bad_dc_res = _awkit(
                ["init", "--dest", str(bad_dc), "--name", "bad_no_docker_dc", "--no-docker", "--devcontainer"]
            )
            self.assertNotEqual(bad_dc_res.returncode, 0)
            self.assertFalse(bad_dc.exists())

            # b) awkit init --no-docker --dry-run 正常预演且零落盘
            dry_host = tmp_dir / "dry_host_proj"
            dry_res = _awkit(["init", "--dest", str(dry_host), "--name", "dry_host_proj", "--no-docker", "--dry-run"])
            self.assertEqual(dry_res.returncode, 0, msg=dry_res.stdout + dry_res.stderr)
            self.assertFalse(dry_host.exists())
            self.assertIn("--no-docker", dry_res.stdout)

            # c) awkit init --no-docker --plugins report-cn,sci-compute,agent-hooks：
            #    零隐式插件-Docker 绑定、无 .docker/、docker=False、base_image=""、lint/brief/doctor/check 全绿
            host_proj = tmp_dir / "host_mode_proj"
            init_res = _awkit(
                [
                    "init",
                    "--dest",
                    str(host_proj),
                    "--name",
                    "host_mode_proj",
                    "--no-docker",
                    "--plugins",
                    "report-cn,sci-compute,agent-hooks",
                ]
            )
            self.assertEqual(init_res.returncode, 0, msg=init_res.stdout + init_res.stderr)
            self.assertFalse((host_proj / ".docker").exists(), "--no-docker 下即使带 report-cn/sci-compute 也不得创建 .docker/")
            self.assertEqual(
                {p.name for p in host_proj.iterdir() if p.is_file()},
                {".gitignore", "AGENTS.md", "README.md"},
            )
            host_manifest_p = host_proj / "ai_docs" / ".kit-manifest.json"
            host_manifest = json.loads(host_manifest_p.read_text(encoding="utf-8"))
            self.assertIs(host_manifest["docker"], False)
            self.assertEqual(host_manifest["project"]["base_image"], "")
            self.assertEqual(sorted(host_manifest["plugins"].keys()), ["agent-hooks", "report-cn", "sci-compute"])
            self.assertFalse(any(k.startswith(".docker/") for k in host_manifest["managed"]))

            host_readme_progress = (host_proj / "README.md").read_text(encoding="utf-8").split("## 未来规划与当前任务", 1)[0]
            self.assertIn("本机无容器模式", host_readme_progress)
            self.assertNotIn("容器服务 `box`", host_readme_progress)
            self.assertNotIn("按需启动容器", host_readme_progress)

            scan_mix = json.loads(_awkit(["scan", str(tmp_dir), "--json"]).stdout)
            modes_by_name = {p["name"]: (p["docker"], p["mode"]) for p in scan_mix["projects"]}
            self.assertEqual(modes_by_name["default_docker_proj"], (True, "docker"))
            self.assertEqual(modes_by_name["host_mode_proj"], (False, "host"))

            lint_tool = host_proj / "ai_src" / "lint.py"
            lint_res = _run([sys.executable, str(lint_tool), "--json"], cwd=host_proj)
            self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
            lint_data = json.loads(lint_res.stdout)
            self.assertTrue(lint_data["ok"], msg=lint_data)
            self.assertEqual(lint_data["issues"], [], msg=lint_data)
            self.assertEqual(lint_data["warnings"], [], msg=lint_data)

            brief_json_res = _run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=host_proj)
            self.assertEqual(brief_json_res.returncode, 0, msg=brief_json_res.stdout + brief_json_res.stderr)
            brief_data = json.loads(brief_json_res.stdout)
            self.assertIs(brief_data["container"]["configured"], False)
            self.assertEqual(brief_data["container"]["mode"], "host")
            brief_txt_res = _run([sys.executable, str(lint_tool), "--brief"], cwd=host_proj)
            self.assertEqual(brief_txt_res.returncode, 0)
            self.assertIn("未启用（本机模式", brief_txt_res.stdout)

            doc_res = _awkit(["doctor", "--dest", str(host_proj), "--json"])
            self.assertEqual(doc_res.returncode, 0, msg=doc_res.stdout + doc_res.stderr)
            doc_data = json.loads(doc_res.stdout)
            self.assertTrue(doc_data["ok"], msg=doc_data)
            self.assertEqual(doc_data["checks"]["docker"]["status"], "ok", msg=doc_data["checks"]["docker"])
            self.assertEqual(doc_data["checks"]["docker"]["warnings"], [], msg=doc_data["checks"]["docker"])
            self.assertEqual(doc_data["checks"]["env"]["status"], "ok", msg=doc_data["checks"]["env"])
            self.assertEqual(doc_data["checks"]["env"]["warnings"], [], msg=doc_data["checks"]["env"])
            self.assertEqual(doc_data["checks"]["governance"]["status"], "ok", msg=doc_data["checks"]["governance"])
            self.assertEqual(doc_data["checks"]["governance"]["warnings"], [], msg=doc_data["checks"]["governance"])
            self.assertEqual(doc_data["checks"]["plugins"]["status"], "ok", msg=doc_data["checks"]["plugins"])

            self.assertEqual(_awkit(["check", "--dest", str(host_proj)]).returncode, 0)

            # d) awkit upgrade（不带 --docker）保持 docker=False 且不重建 .docker/
            up_keep = _awkit(["upgrade", "--dest", str(host_proj)])
            self.assertEqual(up_keep.returncode, 0, msg=up_keep.stdout + up_keep.stderr)
            self.assertFalse((host_proj / ".docker").exists())
            manifest_after_keep = json.loads(host_manifest_p.read_text(encoding="utf-8"))
            self.assertIs(manifest_after_keep["docker"], False)
            self.assertEqual(manifest_after_keep["project"]["base_image"], "")

            # e) awkit upgrade --devcontainer（不带 --docker）快速失败
            up_dc_fail = _awkit(["upgrade", "--dest", str(host_proj), "--devcontainer"])
            self.assertNotEqual(up_dc_fail.returncode, 0)
            self.assertIn("--docker", up_dc_fail.stderr)
            self.assertFalse((host_proj / ".devcontainer").exists())
            self.assertFalse((host_proj / ".docker").exists())

            # f) 移除 manifest 后 awkit upgrade --adopt 干净反推 docker=False
            host_manifest_p.unlink()
            up_adopt = _awkit(["upgrade", "--dest", str(host_proj), "--adopt"])
            self.assertEqual(up_adopt.returncode, 0, msg=up_adopt.stdout + up_adopt.stderr)
            self.assertFalse((host_proj / ".docker").exists())
            adopted_manifest = json.loads(host_manifest_p.read_text(encoding="utf-8"))
            self.assertIs(adopted_manifest["docker"], False)
            self.assertEqual(adopted_manifest["project"]["base_image"], "")
            self.assertEqual(sorted(adopted_manifest["plugins"].keys()), ["agent-hooks", "report-cn", "sci-compute"])
            self.assertEqual(_run([sys.executable, str(lint_tool)], cwd=host_proj).returncode, 0)
            self.assertEqual(_awkit(["check", "--dest", str(host_proj)]).returncode, 0)

            # g) awkit upgrade --docker：--check 返回 1、--diff 预览 4 个容器核心文件、应用后完整启用 Docker 并同步 report-cn
            snap_before_docker = _snapshot_tree(host_proj)
            chk_docker = _awkit(["upgrade", "--dest", str(host_proj), "--docker", "--check"])
            self.assertEqual(chk_docker.returncode, 1, msg=chk_docker.stdout + chk_docker.stderr)
            self.assertEqual(_awkit(["check", "--dest", str(host_proj), "--docker"]).returncode, 1)
            self.assertEqual(_snapshot_tree(host_proj), snap_before_docker)

            diff_docker = _awkit(["upgrade", "--dest", str(host_proj), "--docker", "--diff"])
            self.assertEqual(diff_docker.returncode, 0, msg=diff_docker.stdout + diff_docker.stderr)
            self.assertEqual(_snapshot_tree(host_proj), snap_before_docker)
            for rel_hdr in (
                "+++ b/.docker/compose.yml",
                "+++ b/.docker/Dockerfile",
                "+++ b/.docker/requirements.txt",
                "+++ b/.docker/apt-packages.txt",
            ):
                self.assertIn(rel_hdr, diff_docker.stdout)

            up_docker = _awkit(["upgrade", "--dest", str(host_proj), "--docker"])
            self.assertEqual(up_docker.returncode, 0, msg=up_docker.stdout + up_docker.stderr)
            self.assertIn("docker compose -f .docker/compose.yml", up_docker.stdout)
            for rel_f in (
                ".docker/compose.yml",
                ".docker/Dockerfile",
                ".docker/requirements.txt",
                ".docker/apt-packages.txt",
                ".docker/Dockerfile.dockerignore",
                ".docker/base/Dockerfile.base",
                ".docker/base/requirements.base.txt",
                ".docker/.env",
            ):
                self.assertTrue((host_proj / rel_f).is_file(), f"upgrade --docker 后缺少文件: {rel_f}")

            upgraded_manifest = json.loads(host_manifest_p.read_text(encoding="utf-8"))
            self.assertIs(upgraded_manifest["docker"], True)
            self.assertEqual(upgraded_manifest["project"]["base_image"], base_img)
            self.assertIn(".docker/compose.yml", upgraded_manifest["managed"])

            compose_txt = (host_proj / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: {report_img}", compose_txt)
            self.assertIn("../ai_plugins/report-cn/compose.plugin.yml", compose_txt)
            self.assertIn("HOST_FONTS_DIR", compose_txt)

            lint_after = _run([sys.executable, str(lint_tool), "--json"], cwd=host_proj)
            self.assertEqual(lint_after.returncode, 0, msg=lint_after.stdout + lint_after.stderr)
            lint_after_data = json.loads(lint_after.stdout)
            self.assertTrue(lint_after_data["ok"], msg=lint_after_data)
            self.assertEqual(lint_after_data["issues"], [], msg=lint_after_data)
            self.assertEqual(lint_after_data["warnings"], [], msg=lint_after_data)
            self.assertEqual(_awkit(["check", "--dest", str(host_proj)]).returncode, 0)

            brief_after = json.loads(_run([sys.executable, str(lint_tool), "--brief", "--json"], cwd=host_proj).stdout)
            self.assertIs(brief_after["container"]["configured"], True)
            self.assertEqual(brief_after["container"]["mode"], "local")

            # h) 模拟新电脑 git clone（删除已 gitignore 的 .docker/.env）：doctor 应给出 warn 并提示 --sync-plugins
            (host_proj / ".docker" / ".env").unlink()
            doc_no_env = json.loads(_awkit(["doctor", "--dest", str(host_proj), "--json"]).stdout)
            self.assertEqual(doc_no_env["checks"]["env"]["status"], "warn", msg=doc_no_env["checks"]["env"])
            self.assertTrue(
                any("--sync-plugins" in w for w in doc_no_env["checks"]["env"]["warnings"]),
                msg=doc_no_env["checks"]["env"],
            )

    def test_plugin_upgrade_preserves_untouched_crlf_files_and_prunes_obsolete(self) -> None:
        """文件级插件增量同步：未改动文件须保留原 CRLF 换行与 mtime，仅更新变更/新增文件并清理废弃项。"""
        _ensure_scripts_on_path()
        from awkit import plugins as aw_plugins

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1) 单元测试 sync_plugin_dir_in_place：保留未改动 CRLF 文件、更新改动文件、补齐新文件、清理废弃文件与空目录
            src_plug = tmp_dir / "src_plug"
            dst_plug = tmp_dir / "dst_plug"
            (src_plug / "scripts").mkdir(parents=True)
            (src_plug / "SKILL.md").write_bytes(b"# Skill\nline2\n")
            (src_plug / "plugin.json").write_bytes(b'{"version": "0.2.0"}\n')
            (src_plug / "scripts" / "new_tool.py").write_bytes(b"print('new')\n")

            (dst_plug / "old_dir").mkdir(parents=True)
            (dst_plug / "SKILL.md").write_bytes(b"# Skill\r\nline2\r\n")
            (dst_plug / "plugin.json").write_bytes(b'{"version": "0.1.0"}\r\n')
            (dst_plug / "old_dir" / "obsolete.txt").write_bytes(b"bye\r\n")

            old_mtime = 1700000000.0
            os.utime(dst_plug / "SKILL.md", (old_mtime, old_mtime))

            aw_plugins.sync_plugin_dir_in_place(src_plug, dst_plug)

            # 未改动文件必须保留原始 CRLF 字节与 mtime
            self.assertEqual((dst_plug / "SKILL.md").read_bytes(), b"# Skill\r\nline2\r\n")
            self.assertAlmostEqual((dst_plug / "SKILL.md").stat().st_mtime, old_mtime, delta=1.0)
            # 变更文件已更新、新文件已写入、废弃文件与空目录已清理
            self.assertEqual((dst_plug / "plugin.json").read_bytes(), b'{"version": "0.2.0"}\n')
            self.assertTrue((dst_plug / "scripts" / "new_tool.py").is_file())
            self.assertFalse((dst_plug / "old_dir").exists())
            self.assertEqual(aw_plugins.sha256_dir(dst_plug), aw_plugins.sha256_dir(src_plug))

            # 2) 端到端 awkit upgrade：模拟 Windows core.autocrlf=true 签出的 CRLF 插件在仅 plugin.json 变更时不触碰其余文件
            proj = tmp_dir / "crlf_up_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "crlf_up_proj", "--no-docker", "--plugins", "sci-compute"]).returncode,
                0,
            )
            pdir = proj / "ai_plugins" / "sci-compute"
            skill_p = pdir / "SKILL.md"
            req_p = pdir / "requirements.txt"
            pj_p = pdir / "plugin.json"

            # 将全部文本改为 CRLF，并模拟旧版 plugin.json（同步更新清单摘要以代表干净的旧基线）
            for fp in (skill_p, req_p):
                raw_lf = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
                fp.write_bytes(raw_lf.replace("\n", "\r\n").encode("utf-8"))
                os.utime(fp, (old_mtime, old_mtime))
            pj_data = json.loads(pj_p.read_text(encoding="utf-8"))
            pj_data["version"] = "0.0.9"
            pj_p.write_bytes((json.dumps(pj_data, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n").encode("utf-8"))

            manifest_p = proj / "ai_docs" / ".kit-manifest.json"
            manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
            manifest["plugins"]["sci-compute"]["version"] = "0.0.9"
            manifest["plugins"]["sci-compute"]["digest"] = aw_plugins.sha256_dir(pdir)
            manifest_p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            up_res = _awkit(["upgrade", "--dest", str(proj)])
            self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)
            self.assertIn(b"\r\n", skill_p.read_bytes())
            self.assertIn(b"\r\n", req_p.read_bytes())
            self.assertAlmostEqual(skill_p.stat().st_mtime, old_mtime, delta=1.0)
            self.assertAlmostEqual(req_p.stat().st_mtime, old_mtime, delta=1.0)
            self.assertEqual(json.loads(pj_p.read_text(encoding="utf-8"))["version"], aw_plugins.discover_builtin_plugins()["sci-compute"][1]["version"])
            self.assertEqual(_awkit(["check", "--dest", str(proj)]).returncode, 0)

    def test_upgrade_from_v0_1_0_to_current_baseline_and_add_devcontainer_plugin(self) -> None:
        """端到端模拟 v0.1.0 存量业务项目直接平滑升级至当前版本，并按需加装 vscode-devcontainer 插件。"""
        _ensure_scripts_on_path()
        from awkit import common as aw_common
        from awkit import plugins as aw_plugins

        tpl_ver = aw_common.parse_kit_version()
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "v010_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "v010_proj", "--plugins", "report-cn,remote-docker"]).returncode,
                0,
            )

            # 1) 构造干净的 v0.1.0 状态：旧版 Dockerfile.base / compose.yml / lint.py / remote-docker 0.1.0 + 人类定制 Part B/.env/.gitignore
            agents_p = proj / "AGENTS.md"
            old_agents = re.sub(r"`v\d+\.\d+\.\d+`", "`v0.1.0`", agents_p.read_text(encoding="utf-8"), count=1)
            old_agents = old_agents.replace(
                "\n---\n<!-- KIT:PART-A BEGIN -->",
                "\n- [U] 2026-12-14 保留人类自定义规则\n\n---\n<!-- KIT:PART-A BEGIN -->",
                1,
            )
            agents_p.write_text(old_agents, encoding="utf-8", newline="\n")

            gi_p = proj / ".gitignore"
            gi_p.write_text(gi_p.read_text(encoding="utf-8") + "\n# user custom ignore\nmy_secret_cache/\n", encoding="utf-8", newline="\n")

            env_p = proj / ".docker" / ".env"
            env_p.write_text(env_p.read_text(encoding="utf-8") + "\n# user comment\nCUSTOM_FLAG=keep_me\n", encoding="utf-8", newline="\n")

            base_df_p = proj / ".docker" / "base" / "Dockerfile.base"
            old_base_df = base_df_p.read_text(encoding="utf-8").replace("    openssh-client \\\n    vim", "    openssh-client")
            old_base_df = old_base_df.split("# Pre-create default UID/GID 1000")[0] + 'WORKDIR /workspace\nENTRYPOINT ["/usr/local/bin/kit-entrypoint.sh"]\nCMD ["sleep", "infinity"]\nLABEL template.image_major="1"\n'
            base_df_p.write_text(old_base_df, encoding="utf-8", newline="\n")

            compose_p = proj / ".docker" / "compose.yml"
            old_compose = re.sub(r"^\s*hostname:.*\n", "", compose_p.read_text(encoding="utf-8"), flags=re.MULTILINE)
            compose_p.write_text(old_compose, encoding="utf-8", newline="\n")

            rem_dir = proj / "ai_plugins" / "remote-docker"
            rem_pj = rem_dir / "plugin.json"
            rem_data = json.loads(rem_pj.read_text(encoding="utf-8"))
            rem_data["version"] = "0.1.0"
            rem_pj.write_text(json.dumps(rem_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            rem_skill = rem_dir / "SKILL.md"
            rem_skill.write_text(rem_skill.read_text(encoding="utf-8").replace("Remote-SSH", "旧说明"), encoding="utf-8", newline="\n")

            # 同步将 .kit-manifest.json 标为干净的 v0.1.0 基线（无本地漂移）
            mp = proj / "ai_docs" / ".kit-manifest.json"
            m = json.loads(mp.read_text(encoding="utf-8"))
            m["kit_version"] = "0.1.0"
            m["managed"][".docker/base/Dockerfile.base"] = aw_common.sha256_managed_file(base_df_p, ".docker/base/Dockerfile.base")
            m["managed"][".docker/compose.yml"] = aw_common.sha256_managed_file(compose_p, ".docker/compose.yml")
            m["plugins"]["remote-docker"]["version"] = "0.1.0"
            m["plugins"]["remote-docker"]["digest"] = aw_plugins.sha256_dir(rem_dir)
            mp.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            # 2) awkit check 检测到可升级
            chk_before = _awkit(["check", "--dest", str(proj)])
            self.assertEqual(chk_before.returncode, 1, msg=chk_before.stdout + chk_before.stderr)
            self.assertIn("OUT-OF-SYNC", chk_before.stdout)

            # 3) awkit upgrade 平滑完成零冲突，保留所有人类定制并更新受管文件与内置插件
            up_res = _awkit(["upgrade", "--dest", str(proj)])
            self.assertEqual(up_res.returncode, 0, msg=up_res.stdout + up_res.stderr)
            self.assertIn(f"-> v{tpl_ver}", up_res.stdout)
            self.assertIn("Dockerfile.base 已更新", up_res.stdout)

            new_m = json.loads(mp.read_text(encoding="utf-8"))
            self.assertEqual(new_m["kit_version"], tpl_ver)
            self.assertEqual(new_m["upgrade_status"], "complete")
            self.assertEqual(new_m["pending_conflicts"], [])

            new_agents = agents_p.read_text(encoding="utf-8")
            self.assertIn(f"`v{tpl_ver}`", new_agents)
            self.assertIn("保留人类自定义规则", new_agents)
            self.assertIn("my_secret_cache/", gi_p.read_text(encoding="utf-8"))
            self.assertIn("CUSTOM_FLAG=keep_me", env_p.read_text(encoding="utf-8"))
            self.assertIn("useradd -u 1000 -g 1000", base_df_p.read_text(encoding="utf-8"))
            self.assertIn("vim", base_df_p.read_text(encoding="utf-8"))
            self.assertIn("hostname:", compose_p.read_text(encoding="utf-8"))
            self.assertIn("Remote-SSH", rem_skill.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(rem_pj.read_text(encoding="utf-8"))["version"], "0.1.1")

            # 4) 升级后可按需直接加装 vscode-devcontainer 插件，且 check & lint 全绿
            add_dc = _awkit(["plugin", "add", "vscode-devcontainer", "--dest", str(proj)])
            self.assertEqual(add_dc.returncode, 0, msg=add_dc.stdout + add_dc.stderr)
            self.assertEqual(_awkit(["check", "--dest", str(proj)]).returncode, 0)
            lint_after = _run([sys.executable, str(proj / "ai_src" / "lint.py"), "--json"], cwd=proj)
            self.assertEqual(lint_after.returncode, 0, msg=lint_after.stdout + lint_after.stderr)
            self.assertTrue(json.loads(lint_after.stdout)["ok"])

    def test_wheel_direct_url_fallback_and_ai_friendly_help(self) -> None:
        """wheel 态无 .git 时通过 PEP 610 direct_url.json 解析 commit/source，并校验 --help 场景速查与示例。"""
        from unittest import mock

        _ensure_scripts_on_path()
        from awkit import common as aw_common

        class _FakeDist:
            def __init__(self, payload: str | None) -> None:
                self._payload = payload

            def read_text(self, name: str) -> str | None:
                return self._payload if name == "direct_url.json" else None

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp) / "bundled_no_git"
            fake_root.mkdir()
            valid_direct_url = json.dumps(
                {
                    "url": "https://user:secret_tok@github.com/lmhmx/agent-workspace-kit.git",
                    "vcs_info": {"vcs": "git", "commit_id": "2A898004f85b6faaa6f325d81dd9964cdac96370"},
                }
            )
            with mock.patch.object(aw_common, "REPO_ROOT", fake_root), mock.patch.object(
                aw_common.importlib.metadata, "distribution", return_value=_FakeDist(valid_direct_url)
            ):
                self.assertEqual(aw_common.get_kit_commit(), "2a89800")
                self.assertEqual(aw_common.get_kit_source(), "https://github.com/lmhmx/agent-workspace-kit.git")

            with mock.patch.object(aw_common, "REPO_ROOT", fake_root), mock.patch.object(
                aw_common.importlib.metadata, "distribution", return_value=_FakeDist("{bad json")
            ):
                self.assertEqual(aw_common.get_kit_commit(), "unknown")
                self.assertEqual(aw_common.get_kit_source(), "")

        top_help = _awkit(["--help"])
        self.assertEqual(top_help.returncode, 0, msg=top_help.stdout + top_help.stderr)
        self.assertIn("常见场景速查", top_help.stdout)
        self.assertIn("awkit plugin list", top_help.stdout)
        self.assertIn("--archive-existing", top_help.stdout)
        self.assertIn("--adopt", top_help.stdout)
        self.assertIn("lint.py --sync-plugins", top_help.stdout)

        init_help = _awkit(["init", "--help"])
        self.assertEqual(init_help.returncode, 0, msg=init_help.stdout + init_help.stderr)
        self.assertIn("awkit init --dest", init_help.stdout)
        self.assertNotIn("scripts/create_project.py", init_help.stdout)

        up_help = _awkit(["upgrade", "--help"])
        self.assertEqual(up_help.returncode, 0, msg=up_help.stdout + up_help.stderr)
        self.assertIn("awkit upgrade --dest", up_help.stdout)
        self.assertNotIn("scripts/upgrade_project.py", up_help.stdout)


if __name__ == "__main__":
    unittest.main()
