#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板基线、L2 极简治理门禁、brief 快照（含 @HUMAN/verify/tasks/git）、插件同步与 Docker 引导回归测试。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from _helpers import (
    AWKIT_DIR,
    PLACEHOLDER_RE,
    PLUGINS_DIR,
    REPO_ROOT,
    TEMPLATE_DIR,
    _awkit,
    _check_md_links,
    _ensure_scripts_on_path,
    _run,
    _tpl_version_and_series,
)


class GovernanceTests(unittest.TestCase):
    def test_outer_governance(self) -> None:
        self.assertFalse((REPO_ROOT / ".awkit" / "manifest.json").exists())
        self.assertFalse((REPO_ROOT / "docs" / "dev" / "changelog.md").exists())
        self.assertFalse((REPO_ROOT / ".git" / "hooks" / "pre-commit").exists())

        for doc in (REPO_ROOT / "README.md", REPO_ROOT / "AGENTS.md", REPO_ROOT / "docs" / "dev" / "decisions.md"):
            self.assertEqual(_check_md_links(doc), [], f"{doc} 存在断链")

        res = _awkit(["lint", "--json"])
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["issues"], [])

        tpl_res = _awkit(["lint", "--dest", "template", "--json"])
        self.assertEqual(tpl_res.returncode, 0, msg=tpl_res.stdout + tpl_res.stderr)
        tpl_data = json.loads(tpl_res.stdout)
        self.assertTrue(tpl_data["ok"])
        self.assertEqual(tpl_data["issues"], [])
        self.assertEqual(tpl_data["warnings"], [])

    def test_template_compose_dockerfile_and_baseline_specs(self) -> None:
        self.assertFalse((TEMPLATE_DIR / ".docker").exists())
        agents_txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("# Part A · 本项目 AI 操作规范", agents_txt)
        self.assertIn("# Part B · 通用协作约定", agents_txt)
        self.assertNotIn("KIT:PART-B", agents_txt)
        self.assertNotIn("🔒", agents_txt)
        self.assertNotIn("manifest.json", agents_txt)
        self.assertNotIn(".docker/", agents_txt)

        readme_txt = (TEMPLATE_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("{{PROJECT_TITLE}}", readme_txt)
        self.assertIn("## 当前进展", readme_txt)
        self.assertIn("不强依赖任何外部工具", readme_txt)
        self.assertNotIn(".docker/", readme_txt)

        cfg = json.loads((TEMPLATE_DIR / ".awkit" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["enabled"], ["governance"])
        self.assertEqual(cfg["enabled_plugins"], [])
        self.assertIn("verify", cfg)

        proj_docker_tpl = AWKIT_DIR / "docker_base" / "project_template"
        compose_txt = (proj_docker_tpl / "compose.yml").read_text(encoding="utf-8")
        self.assertIn("box:", compose_txt)
        self.assertIn("init: true", compose_txt)
        self.assertIn('security_opt: ["no-new-privileges:true"]', compose_txt)

        df_txt = (proj_docker_tpl / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM ${BASE_IMAGE}", df_txt)
        self.assertNotIn("AWKIT_SPEC=git+", df_txt)

    def test_version_and_docker_stack_alignment(self) -> None:
        _ensure_scripts_on_path()
        from awkit import common as kit_common
        from awkit import plugin_sync as psync

        _, img_major = _tpl_version_and_series()
        base_img = f"common-ai-base:{img_major}"

        base_df = (AWKIT_DIR / "docker_base" / "Dockerfile.base").read_text(encoding="utf-8")
        self.assertIn(f'LABEL template.image_major="{img_major}"', base_df)
        self.assertIn("/opt/awkit", base_df)
        self.assertIn("kit-entrypoint.sh", base_df)
        self.assertIn("ENTRYPOINT", base_df)

        base_req = (AWKIT_DIR / "docker_base" / "requirements.base.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {base_img}", base_req)

        doc_img = f"common-ai-report:{img_major}"
        doc_df = (PLUGINS_DIR / "report-cn" / "docker" / "Dockerfile.report").read_text(encoding="utf-8")
        self.assertIn(f"ARG BASE_IMAGE={base_img}", doc_df)
        self.assertIn("FROM ${BASE_IMAGE}", doc_df)
        self.assertIn(f'LABEL template.image_major="{img_major}"', doc_df)
        self.assertIn("10-fonts.sh", doc_df)
        self.assertIn("libreoffice-math", doc_df)
        self.assertIn("fonts-opensymbol", doc_df)

        doc_req = (PLUGINS_DIR / "report-cn" / "docker" / "requirements.report.txt").read_text(encoding="utf-8")
        self.assertIn(f"# Docker Image: {doc_img}", doc_req)

        rep_manifest = json.loads((PLUGINS_DIR / "report-cn" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(rep_manifest["contributions"]["docker"]["base_image"], doc_img)
        self.assertEqual(rep_manifest["contributions"]["docker"]["base_from"], "base")

        tpl_compose = (AWKIT_DIR / "docker_base" / "project_template" / "compose.yml").read_text(encoding="utf-8")
        self.assertEqual(kit_common.parse_base_image(), base_img)
        self.assertEqual(kit_common.parse_default_base_image_from_compose(tpl_compose), base_img)

    def test_l2_governance_gates_and_free_editing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "l2_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "l2_proj", "--plugins", "none"]).returncode,
                0,
            )

            # 1) 人类可自由改写 AGENTS.md（无 KIT:PART-B、无日期后缀、超长条目、自定义标题）与 decisions.md，0 告警 0 错误
            agents_p = dest / "AGENTS.md"
            agents_p.write_text(
                "# 我的项目 AI 指南\n\n"
                "- 自由写法条目，不带括号日期也超过一百二十个字的超长说明文本：" + ("甲" * 130) + "\n\n"
                "## 自定义段落\n\n随便写什么都可以，不会被格式警察拦截。\n",
                encoding="utf-8",
            )
            (dest / "docs" / "dev" / "decisions.md").write_text(
                "# 决策\n\n## D001 自定义长标题\n\n" + ("\n".join(f"- 行 {i}" for i in range(20))) + "\n",
                encoding="utf-8",
            )
            free_res = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(free_res["ok"], msg=free_res)
            self.assertEqual(free_res["issues"], [])
            self.assertEqual(free_res["warnings"], [])

            # 2) .gitignore 缺少敏感密钥忽略规则时阻断
            gi_p = dest / ".gitignore"
            orig_gi = gi_p.read_text(encoding="utf-8")
            gi_p.write_text("__pycache__/\n", encoding="utf-8")
            bad_gi = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(bad_gi.returncode, 1)
            self.assertIn(".gitignore", json.loads(bad_gi.stdout)["issues"][0])
            gi_p.write_text(orig_gi, encoding="utf-8")

            # 3) 核心文档断链时阻断（忽略代码块与反引号内文本）
            rm_p = dest / "README.md"
            orig_rm = rm_p.read_text(encoding="utf-8")
            rm_p.write_text(orig_rm + "\n查看 [不存在](docs/missing_file.md)。\n", encoding="utf-8")
            bad_link = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(bad_link.returncode, 1)
            self.assertIn("断链", json.loads(bad_link.stdout)["issues"][0])
            rm_p.write_text(orig_rm, encoding="utf-8")

    def test_lint_dispatch_plugin_isolation_and_brief_features(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "brief_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "brief_proj", "--plugins", "report-cn"]).returncode,
                0,
            )

            # 1) 插件 load_error 隔离 + 保留名 governance 禁止覆盖
            hijack_dir = dest / ".awkit" / "plugins" / "hijack-gov"
            (hijack_dir / "checks").mkdir(parents=True, exist_ok=True)
            (hijack_dir / "SKILL.md").write_text("---\nname: hijack-gov\ndescription: test\n---\n# test\n", encoding="utf-8")
            (hijack_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "hijack-gov",
                        "name": "Hijack Gov",
                        "version": "1.0.0",
                        "requires_kit": ">=0.2.0",
                        "description": "test reserved governance check",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                        "contributions": {"checks": {"dir": "checks", "enable": ["zz"]}},
                    }
                ),
                encoding="utf-8",
            )
            (hijack_dir / "checks" / "check_zz.py").write_text(
                'NAME = "governance"\ndef run(ctx):\n    return [], []\n',
                encoding="utf-8",
            )
            plug_list = json.loads(_awkit(["lint", "--dest", str(dest), "--list", "--json"]).stdout)
            self.assertIn("check_zz", plug_list["load_errors"])
            shutil.rmtree(hijack_dir)

            # 2) `@HUMAN` 两态批注 + verify + tasks + 中文路径 git status
            (dest / "src" / "core").mkdir(parents=True, exist_ok=True)
            (dest / "src" / "core" / "app.py").write_text(
                "# @HUMAN: 确认此处阈值\n# @HUMAN[to be reviewed]: 已改好待验收\nVALUE = 1\n",
                encoding="utf-8",
            )
            (dest / "中文技术方案.md").write_text("# 方案\n", encoding="utf-8")
            tasks_dir = dest / "docs" / "dev" / "tasks"
            tasks_dir.mkdir(parents=True, exist_ok=True)
            (tasks_dir / "roadmap.md").write_text("# 计划\n\n- [x] 已完成\n- [ ] 待办\n", encoding="utf-8")

            cfg_p = dest / ".awkit" / "config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            py_exe = f'"{sys.executable}"'
            cfg["verify"] = {
                "unit": {"cmd": f"{py_exe} -c \"print('UNIT_OK')\"", "paths": ["src/core/"], "desc": "核心单测"},
                "fail_case": f"{py_exe} -c \"import sys; sys.exit(3)\"",
            }
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            brief_res = _awkit(["brief", "--dest", str(dest), "--json"])
            self.assertEqual(brief_res.returncode, 0, msg=brief_res.stdout + brief_res.stderr)
            bdata = json.loads(brief_res.stdout)
            self.assertTrue(bdata["ok"])
            self.assertEqual([p["id"] for p in bdata["plugins"]], ["report-cn"])
            self.assertEqual([h["status"] for h in bdata["human_notes"]], ["open", "to_be_reviewed"])
            self.assertEqual(bdata["tasks"][0]["open"], 1)
            self.assertEqual(bdata["tasks"][0]["done"], 1)
            self.assertEqual(len(bdata["verify"]), 2)
            self.assertTrue(any("中文技术方案.md" in u for u in bdata["git"]["dirty_preview"]))

            # 3) verify --list / --changed / failure exit code
            self.assertEqual(_run(["git", "config", "user.email", "t@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=dest).returncode, 0)
            (dest / "src" / "core" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            v_chg = _awkit(["run", "--verify", "--changed", "--json", "--dest", str(dest)])
            self.assertEqual(v_chg.returncode, 0, msg=v_chg.stdout + v_chg.stderr)
            self.assertEqual(json.loads(v_chg.stdout)["selected"], ["unit"])
            self.assertEqual(_awkit(["run", "--verify", "fail_case", "--dest", str(dest)]).returncode, 1)

    def test_sync_plugins_docker_bootstrap_hints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            proj = tmp_dir / "boot_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "boot_proj", "--docker", "--plugins", "report-cn"]).returncode,
                0,
            )
            _ensure_scripts_on_path()
            from awkit import docker_images

            with mock.patch.object(docker_images, "is_in_container", return_value=False), mock.patch.object(
                docker_images.shutil, "which", return_value="docker"
            ), mock.patch.object(docker_images, "docker_image_exists", side_effect=[False, False]):
                b_miss = docker_images.inspect_docker_bootstrap(proj)
            self.assertEqual(b_miss["status"], "missing_base_images")
            self.assertEqual(b_miss["missing_images"], ["base", "report-cn"])
            self.assertIn("awkit docker build base report-cn --dest .", b_miss["recommended_command"])

            with mock.patch.object(docker_images, "is_in_container", return_value=False), mock.patch.object(
                docker_images.shutil, "which", return_value="docker"
            ), mock.patch.object(docker_images, "docker_image_exists", return_value=True):
                b_ready = docker_images.inspect_docker_bootstrap(proj)
            self.assertEqual(b_ready["status"], "ready")
            self.assertEqual(b_ready["recommended_command"], "docker compose -f .docker/compose.yml up -d --build")

    def test_zero_warning_baseline_on_template_and_fresh_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "fresh_zero_warn"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "fresh_zero_warn", "--plugins", "none"]).returncode,
                0,
            )
            lint_res = _awkit(["lint", "--dest", str(proj), "--json"])
            self.assertEqual(lint_res.returncode, 0, msg=lint_res.stdout + lint_res.stderr)
            lint_data = json.loads(lint_res.stdout)
            self.assertTrue(lint_data["ok"])
            self.assertEqual(lint_data["issues"], [])
            self.assertEqual(lint_data["warnings"], [])
            self.assertFalse((proj / ".awkit" / "PLUGINS.md").exists())

    def test_protected_dirs_and_brief_human_scan_prioritization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "prot_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "prot_proj", "--plugins", "none"]).returncode,
                0,
            )
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "t@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=dest).returncode, 0)

            (dest / "reference").mkdir(parents=True, exist_ok=True)
            (dest / "releases").mkdir(parents=True, exist_ok=True)
            (dest / "reference" / "spec.txt").write_text("orig\n# @HUMAN: ignore me\n", encoding="utf-8")
            (dest / "releases" / "v1.txt").write_text("frozen\n# @HUMAN: ignore me\n", encoding="utf-8")
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=dest).returncode, 0)

            # 1) releases/ 新增未跟踪文件允许通过（0 issues, 0 warnings）；reference/ 新增给软告警（exit 0）
            (dest / "releases" / "v2.txt").write_text("new batch\n", encoding="utf-8")
            rel_ok = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(rel_ok["ok"], msg=rel_ok)
            self.assertEqual(rel_ok["issues"], [])
            self.assertEqual(rel_ok["warnings"], [])

            (dest / "reference" / "new_ref.txt").write_text("new ref\n", encoding="utf-8")
            ref_warn_res = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(ref_warn_res.returncode, 0, msg=ref_warn_res.stdout + ref_warn_res.stderr)
            ref_warn = json.loads(ref_warn_res.stdout)
            self.assertTrue(ref_warn["ok"])
            self.assertTrue(any("reference/" in w for w in ref_warn["warnings"]), msg=ref_warn)
            (dest / "reference" / "new_ref.txt").unlink()
            (dest / "releases" / "v2.txt").unlink()

            # 2) 修改已提交的 releases/ 或 reference/ 文件均阻断（exit 1）
            (dest / "releases" / "v1.txt").write_text("tampered\n", encoding="utf-8")
            rel_bad = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(rel_bad.returncode, 1)
            self.assertTrue(any("releases/" in i for i in json.loads(rel_bad.stdout)["issues"]))
            self.assertEqual(_run(["git", "checkout", "--", "releases/v1.txt"], cwd=dest).returncode, 0)

            (dest / "reference" / "spec.txt").unlink()
            ref_bad = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(ref_bad.returncode, 1)
            self.assertTrue(any("reference/" in i for i in json.loads(ref_bad.stdout)["issues"]))
            self.assertEqual(_run(["git", "checkout", "--", "reference/spec.txt"], cwd=dest).returncode, 0)

            # 3) brief 全项目 `@HUMAN` 扫描：覆盖 tests/、跳过 AGENTS.md 与 reference/releases、优先 open 并报告截断
            (dest / "tests").mkdir(parents=True, exist_ok=True)
            review_lines = "\n".join(f"# @HUMAN[to be reviewed]: item {i}" for i in range(16))
            (dest / "tests" / "test_app.py").write_text(
                review_lines + "\n# @HUMAN(alice): 确认边界输入\n",
                encoding="utf-8",
            )
            brief_j = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(brief_j["handoff_reminder"])
            self.assertEqual(brief_j["human_notes_total"], {"open": 1, "to_be_reviewed": 16})
            self.assertEqual(brief_j["human_notes_truncated"], 2)
            self.assertEqual(len(brief_j["human_notes"]), 15)
            self.assertEqual(brief_j["human_notes"][0]["file"], "tests/test_app.py")
            self.assertEqual(brief_j["human_notes"][0]["status"], "open")
            self.assertFalse(any(h["file"].startswith(("reference/", "releases/")) or h["file"] == "AGENTS.md" for h in brief_j["human_notes"]))

            brief_txt = _awkit(["brief", "--dest", str(dest)]).stdout
            self.assertIn("已截断显示", brief_txt)

            # 4) 更新 docs/dev/tasks/ 后 handoff_reminder 清除
            (dest / "docs" / "dev" / "tasks").mkdir(parents=True, exist_ok=True)
            (dest / "docs" / "dev" / "tasks" / "feat.md").write_text("# Feat\n- [ ] wip\n", encoding="utf-8")
            brief_j2 = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertFalse(brief_j2["handoff_reminder"])

            # 5) 源码中的字符串字面量/正则不误报，仅真实注释触发 `@HUMAN`
            (dest / "src" / "code_comments.py").write_text(
                'PAT = "@HUMAN"\n'
                'MSG = "see # @HUMAN inside string"\n'
                'x = 1  # @HUMAN: 行内注释应命中\n',
                encoding="utf-8",
            )
            (dest / "src" / "app.ts").write_text(
                'const s = "// @HUMAN inside ts string";\n'
                'const y = 2; // @HUMAN: ts 注释应命中\n',
                encoding="utf-8",
            )
            brief_j3 = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            code_hits = [h for h in brief_j3["human_notes"] if h["file"] in ("src/code_comments.py", "src/app.ts")]
            self.assertEqual([(h["file"], h["line"]) for h in code_hits], [("src/app.ts", 2), ("src/code_comments.py", 3)])

    def test_lint_detects_docker_plugin_sync_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "drift_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "drift_proj", "--docker", "--plugins", "none"]).returncode,
                0,
            )
            cfg_p = dest / ".awkit" / "config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["enabled_plugins"] = ["sci-compute", "report-cn"]
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            lint_drift = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(lint_drift["ok"])
            self.assertTrue(any("awkit plugin sync" in w for w in lint_drift["warnings"]), msg=lint_drift)

            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(dest)]).returncode, 0)
            lint_clean = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertEqual(lint_clean["warnings"], [])

            # .awkit/PLUGINS.md 修改或删除后均触发漂移告警，sync 后恢复归零
            pdoc = dest / ".awkit" / "PLUGINS.md"
            self.assertTrue(pdoc.is_file())
            pdoc.write_text("# tampered\n", encoding="utf-8")
            pdoc_drift = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(any("PLUGINS.md" in w for w in pdoc_drift["warnings"]), msg=pdoc_drift)
            pdoc.unlink()
            pdoc_miss = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(any("PLUGINS.md" in w for w in pdoc_miss["warnings"]), msg=pdoc_miss)
            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(dest)]).returncode, 0)
            pdoc_clean = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertEqual(pdoc_clean["warnings"], [])

    def test_l1_dependency_lint_fail_closed_brief_and_verify_enhancements(self) -> None:
        import ast

        # 1) 4 层单向依赖 DAG 守卫 + lint_checks 极窄公开契约
        def _imports_of(rel_path: str) -> list[str]:
            src = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
            tree = ast.parse(src)
            mods: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.level, 0 if rel_path == "awkit/common.py" else -1)
                    if node.level > 0:
                        mods.append(node.module or "")
                    elif node.module and node.module.startswith("awkit"):
                        mods.append(node.module.removeprefix("awkit."))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("awkit"):
                            mods.append(alias.name.removeprefix("awkit."))
            return mods

        common_src = (REPO_ROOT / "awkit" / "common.py").read_text(encoding="utf-8")
        tree = ast.parse(common_src)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, f"common.py 禁止相对导入同包模块: {ast.dump(node)}")
                if node.module:
                    self.assertFalse(node.module.startswith("awkit"), f"common.py 禁止导入 awkit.*: {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith("awkit"), f"common.py 禁止导入 awkit: {alias.name}")

        l3_l4_mods = {"brief", "lint", "plugins", "docker_images", "creator", "cli"}
        for l2_path in (
            "awkit/plugin_sdk.py",
            "awkit/plugin_schema.py",
            "awkit/plugin_sync.py",
            "awkit/wheel_builder.py",
            "awkit/verify.py",
            "awkit/lint_checks/__init__.py",
            "awkit/lint_checks/check_governance.py",
        ):
            bad_l2 = [m for m in _imports_of(l2_path) if m.split(".")[0] in l3_l4_mods]
            self.assertEqual(bad_l2, [], f"{l2_path} 禁止反向依赖 L3/L4: {bad_l2}")

        for l3_path in (
            "awkit/brief.py",
            "awkit/lint.py",
            "awkit/plugins.py",
            "awkit/docker_images.py",
            "awkit/creator.py",
        ):
            bad_l3 = [m for m in _imports_of(l3_path) if m.split(".")[0] == "cli"]
            self.assertEqual(bad_l3, [], f"{l3_path} 禁止反向依赖 L4 cli: {bad_l3}")
        self.assertNotIn("docker_images", [m.split(".")[0] for m in _imports_of("awkit/plugins.py")])
        self.assertNotIn("plugins", [m.split(".")[0] for m in _imports_of("awkit/docker_images.py")])

        _ensure_scripts_on_path()
        import awkit.lint_checks as lc_pkg
        self.assertEqual(lc_pkg.__all__, ["LintContext", "resolve_path"])
        self.assertFalse(hasattr(lc_pkg, "BOX_BASE_IMAGE_BEGIN"))
        self.assertFalse(hasattr(lc_pkg, "write_docker_env"))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "enh_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--plugins", "none"]).returncode, 0)

            # 2) lint 对损坏/未知插件 fail-closed，docs/*.md 断链可检出
            cfg_p = dest / ".awkit" / "config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["enabled_plugins"] = ["nonexistent-plugin"]
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            bad_lint = _awkit(["lint", "--dest", str(dest), "--json"])
            self.assertEqual(bad_lint.returncode, 1, msg=bad_lint.stdout + bad_lint.stderr)
            self.assertFalse(json.loads(bad_lint.stdout)["ok"])
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--list"]).returncode, 1)

            bad_brief = _awkit(["brief", "--dest", str(dest), "--json"])
            self.assertEqual(bad_brief.returncode, 1, msg=bad_brief.stdout + bad_brief.stderr)
            self.assertFalse(json.loads(bad_brief.stdout)["ok"])

            cfg["enabled_plugins"] = []
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (dest / "docs" / "guide.md").write_text("查看 [坏链](missing_target.md)\n", encoding="utf-8")
            docs_lint = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(docs_lint.returncode, 1)
            self.assertTrue(any("断链" in i for i in json.loads(docs_lint.stdout)["issues"]))
            (dest / "docs" / "guide.md").unlink()

            # 3) Python 三引号 docstring 不误报 `@HUMAN`，--all-human 不截断
            lines_open = "\n".join(f"# @HUMAN: todo {i}" for i in range(18))
            (dest / "src" / "tri.py").write_text(
                '"""\n'
                "docstring line # @HUMAN: should be ignored\n"
                '"""\n'
                + lines_open
                + '\nx = 1  # @HUMAN: tail\n',
                encoding="utf-8",
            )
            b_trunc = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertEqual(len(b_trunc["human_notes"]), 15)
            self.assertEqual(b_trunc["human_notes_truncated"], 4)
            self.assertFalse(any("should be ignored" in h["text"] for h in b_trunc["human_notes"]))

            b_all = json.loads(_awkit(["brief", "--dest", str(dest), "--all-human", "--json"]).stdout)
            self.assertEqual(len(b_all["human_notes"]), 19)
            self.assertEqual(b_all["human_notes_truncated"], 0)

            # 4) verify: 自动注入 .venv 到 PATH、--fail-fast 与 remote-ssh 阻断 --docker
            venv_bin = dest / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            venv_bin.mkdir(parents=True, exist_ok=True)
            cfg["verify"] = {
                "v_env": f'"{sys.executable}" -c "import os; assert str(r\'{venv_bin.resolve()}\') in os.environ[\'PATH\']"',
                "v_fail": f'"{sys.executable}" -c "import sys; sys.exit(2)"',
                "v_after": f'"{sys.executable}" -c "print(\'SHOULD_NOT_RUN\')"',
            }
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"VIRTUAL_ENV": ""}, clear=False):
                _ensure_scripts_on_path()
                from awkit import verify as kit_verify

                self.assertEqual(kit_verify.run_verify(dest, names=["v_env"]), 0)

            ff_res = _awkit(["run", "--verify", "--all", "--fail-fast", "--json", "--dest", str(dest)])
            self.assertEqual(ff_res.returncode, 1)
            ff_data = json.loads(ff_res.stdout)
            self.assertEqual([r["name"] for r in ff_data["results"]], ["v_env", "v_fail"])

            (dest / ".docker").mkdir(parents=True, exist_ok=True)
            (dest / ".docker" / "compose.yml").write_text("services:\n  box:\n    image: x\n", encoding="utf-8")
            (dest / ".docker" / ".env").write_text("DOCKER_TARGET=remote-ssh\n", encoding="utf-8")
            rem_res = _awkit(["run", "--verify", "v_env", "--docker", "--json", "--dest", str(dest)])
            self.assertEqual(rem_res.returncode, 1)
            self.assertIn("remote-ssh", json.loads(rem_res.stdout)["error"])

    def test_p0_governance_brief_and_corrupt_config_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "p0_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "p0_proj", "--plugins", "none"]).returncode, 0)
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "t@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=dest).returncode, 0)

            # 1) check_governance: 子目录 docs/nested/sub.md 断链可检出，HTML 注释内示例链接不误报
            (dest / "docs" / "nested").mkdir(parents=True, exist_ok=True)
            (dest / "docs" / "nested" / "sub.md").write_text(
                "<!-- [示例](not_exist_comment.md) -->\n正文 [真断链](missing_nested.md)\n",
                encoding="utf-8",
            )
            g_nested = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(g_nested.returncode, 1)
            issues_txt = "\n".join(json.loads(g_nested.stdout)["issues"])
            self.assertIn("missing_nested.md", issues_txt)
            self.assertNotIn("not_exist_comment.md", issues_txt)
            (dest / "docs" / "nested" / "sub.md").write_text("<!-- [示例](not_exist_comment.md) -->\n正常文档。\n", encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 0)

            # 2) check_governance: git mv releases/v1.txt moved_out.txt 必须被拦截
            (dest / "releases").mkdir(parents=True, exist_ok=True)
            (dest / "releases" / "v1.txt").write_text("frozen\n", encoding="utf-8")
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "mv", "releases/v1.txt", "moved_out.txt"], cwd=dest).returncode, 0)
            mv_res = _awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"])
            self.assertEqual(mv_res.returncode, 1)
            self.assertTrue(any("releases/" in i for i in json.loads(mv_res.stdout)["issues"]))
            self.assertEqual(_run(["git", "reset", "--hard", "HEAD"], cwd=dest).returncode, 0)

            # 3) brief: Rust 生命周期 'a 不误吞后续 // @HUMAN 注释，且已移除 --agents 死参数
            (dest / "src" / "lib.rs").write_text(
                "pub fn f<'a>(x: &'a str) -> &'a str { x } // @HUMAN: 检查生命周期\n",
                encoding="utf-8",
            )
            b_rust = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(any(h["file"] == "src/lib.rs" and h["status"] == "open" for h in b_rust["human_notes"]), msg=b_rust)
            self.assertEqual(_awkit(["brief", "--dest", str(dest), "--agents", "AGENTS.md"]).returncode, 2)

            # 4) 损坏 .awkit/config.json: brief/lint/remove/init --in-place/run 均 fail-closed 且不覆写原文件
            cfg_p = dest / ".awkit" / "config.json"
            bad_bytes = b'{"enabled": ["governance", '
            cfg_p.write_bytes(bad_bytes)
            b_bad = _awkit(["brief", "--dest", str(dest), "--json"])
            self.assertEqual(b_bad.returncode, 1)
            b_bad_j = json.loads(b_bad.stdout)
            self.assertFalse(b_bad_j["ok"])
            self.assertTrue(bool(b_bad_j.get("config_error")))
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--json"]).returncode, 1)
            self.assertEqual(_awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)]).returncode, 1)
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--in-place"]).returncode, 1)
            self.assertEqual(cfg_p.read_bytes(), bad_bytes, "损坏的 config.json 绝不能被覆写")

    def test_d059_config_schema_lint_isolation_and_git_status(self) -> None:
        _ensure_scripts_on_path()
        from awkit import common as kit_common
        from awkit.lint_checks import LintContext

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d059_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "d059_proj", "--plugins", "none"]).returncode, 0)
            cfg_p = dest / ".awkit" / "config.json"

            # 1) Schema 类型错误（enabled_plugins 为字符串）在 brief/lint fail-closed，且 brief 不重复拼接 3 遍错误
            cfg_p.write_text(json.dumps({"enabled": ["governance"], "enabled_plugins": "report-cn"}), encoding="utf-8")
            b_type_bad = _awkit(["brief", "--dest", str(dest), "--json"])
            self.assertEqual(b_type_bad.returncode, 1)
            b_type_j = json.loads(b_type_bad.stdout)
            self.assertFalse(b_type_j["ok"])
            self.assertEqual(b_type_j["error"].count("enabled_plugins"), 1)
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--json"]).returncode, 1)

            # 2) 未知顶层键触发 lint 告警，--config 自定义配置文件生效
            cfg_p.write_text(json.dumps({"enabled": ["governance"], "enable_plugins": ["report-cn"]}), encoding="utf-8")
            w_res = json.loads(_awkit(["lint", "--dest", str(dest), "--only", "governance", "--json"]).stdout)
            self.assertTrue(w_res["ok"])
            self.assertTrue(any("未知顶层配置键" in w for w in w_res["warnings"]), msg=w_res)

            cfg_p.write_text(json.dumps({"enabled": ["governance"], "enabled_plugins": []}), encoding="utf-8")
            custom_cfg = dest / ".awkit" / "custom.json"
            custom_cfg.write_text(json.dumps({"enabled": ["governance"], "enabled_plugins": ["sci-compute"]}), encoding="utf-8")
            custom_list = json.loads(_awkit(["lint", "--dest", str(dest), "--config", str(custom_cfg), "--list", "--json"]).stdout)
            self.assertTrue(custom_list["ok"])
            custom_brief = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)
            self.assertEqual(custom_brief["plugins"], [])

            # 3) 两插件注册冲突 CLI flag 时 awkit lint --list 与 --only governance 不崩溃并记录 load_errors
            for pid, cname in (("flag-a", "flag_a"), ("flag-b", "flag_b")):
                pdir = dest / ".awkit" / "plugins" / pid
                (pdir / "checks").mkdir(parents=True, exist_ok=True)
                (pdir / "SKILL.md").write_text(f"---\nname: {pid}\ndescription: t\n---\n", encoding="utf-8")
                (pdir / "checks" / f"check_{cname}.py").write_text(
                    "from awkit.lint_checks import LintContext\n"
                    f'NAME = "{cname}"\n'
                    'DESCRIPTION = "dup flag"\n'
                    "def register_args(parser):\n"
                    '    parser.add_argument("--dup-flag", default="")\n'
                    "def run(ctx: LintContext):\n"
                    "    return [], []\n",
                    encoding="utf-8",
                )
                (pdir / "plugin.json").write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "id": pid,
                            "name": pid,
                            "version": "0.1.0",
                            "requires_kit": ">=0.2.0",
                            "description": "dup flag test",
                            "activation": {"when": "t", "skill": "SKILL.md"},
                            "contributions": {"checks": {"dir": "checks", "enable": [cname]}},
                        }
                    ),
                    encoding="utf-8",
                )
            dup_list = json.loads(_awkit(["lint", "--dest", str(dest), "--list", "--json"]).stdout)
            self.assertTrue(dup_list["load_errors"], msg=dup_list)
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 0)
            shutil.rmtree(dest / ".awkit" / "plugins" / "flag-a")
            shutil.rmtree(dest / ".awkit" / "plugins" / "flag-b")

            # 4) LintContext.options() 不被 config["plugins"][pid] 交叉污染
            ctx = LintContext(
                root=dest,
                config={
                    "options": {"level": "opt", "markdown": {"level": "chk"}},
                    "plugins": {"report-cn": {"level": "tool_leak"}},
                },
                check_plugins={"markdown": "report-cn"},
                plugin_default_options={"report-cn": {"level": "default"}},
            )
            self.assertEqual(ctx.options("markdown")["level"], "chk")
            ctx2 = LintContext(
                root=dest,
                config={"options": {"level": "opt"}, "plugins": {"report-cn": {"level": "tool_leak"}}},
                check_plugins={"markdown": "report-cn"},
                plugin_default_options={"report-cn": {"level": "default"}},
            )
            self.assertEqual(ctx2.options("markdown")["level"], "opt")

            # 5) collect_git_status 含空格路径与重命名解析正确
            self.assertEqual(_run(["git", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.email", "t@example.com"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "config", "user.name", "Tester"], cwd=dest).returncode, 0)
            (dest / "releases").mkdir(parents=True, exist_ok=True)
            (dest / "releases" / "my report v1.txt").write_text("v1\n", encoding="utf-8")
            self.assertEqual(_run(["git", "add", "-A"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "commit", "-m", "init"], cwd=dest).returncode, 0)
            self.assertEqual(_run(["git", "mv", "releases/my report v1.txt", "my report moved.txt"], cwd=dest).returncode, 0)
            is_git, entries = kit_common.collect_git_status(dest)
            self.assertTrue(is_git)
            ren = [e for e in entries if e[0] == "R"]
            self.assertEqual(ren, [("R", " ", ["releases/my report v1.txt", "my report moved.txt"])])
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "governance"]).returncode, 1)

            # 6) 代码注释说明文提及 @HUMAN 不误报，管理项目自身 brief 0 误报
            (dest / "src" / "note_mentions.py").write_text(
                "# 说明：这里只是解释 // @HUMAN 注释解析逻辑，不是待办\n"
                "# @HUMAN 真实待办（起首）\n"
                "x = 1  # @HUMAN: 行尾带冒号待办\n",
                encoding="utf-8",
            )
            b_notes = json.loads(_awkit(["brief", "--dest", str(dest), "--json"]).stdout)["human_notes"]
            nm_hits = [(h["line"], h["status"]) for h in b_notes if h["file"] == "src/note_mentions.py"]
            self.assertEqual(nm_hits, [(2, "open"), (3, "open")], msg=b_notes)

            outer_brief = json.loads(_awkit(["brief", "--dest", str(REPO_ROOT), "--json"]).stdout)
            self.assertEqual(outer_brief["human_notes"], [], msg=outer_brief["human_notes"])


if __name__ == "__main__":
    unittest.main()
