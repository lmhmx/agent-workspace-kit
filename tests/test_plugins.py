#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""混合模式插件契约、内置 4 插件、Drop-in 插件、单文件覆写与扩展工具回归测试。"""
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
    PLUGINS_DIR,
    REPO_ROOT,
    _awkit,
    _ensure_scripts_on_path,
    _tpl_version_and_series,
)


class PluginsTests(unittest.TestCase):
    def test_builtin_plugins_contract_and_registry(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps
        from awkit import plugins as kit_plugins

        self.assertFalse((REPO_ROOT / "packs").exists())
        self.assertFalse((PLUGINS_DIR / "report-cn" / "compose.plugin.yml").exists())

        builtin = kit_plugins.discover_builtin_plugins()
        self.assertEqual(
            sorted(builtin.keys()),
            ["report-cn", "sci-compute", "vscode-devcontainer"],
        )
        self.assertEqual(ps.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in builtin.items()]), [])

        for pid, (pdir, _pdata) in builtin.items():
            data, errs = ps.validate_plugin_dir(pdir)
            self.assertIsNotNone(data)
            self.assertEqual(errs, [], msg=f"{pid}: {errs}")
            self.assertEqual(data["id"], pid)

        self.assertFalse(hasattr(kit_plugins, "discover_active_plugins"))
        self.assertFalse(hasattr(kit_plugins, "sync_plugins"))

        # plugin list 平铺展示内置插件与能力标签，plugin --help 分组清晰
        plist_txt = _awkit(["plugin", "list"]).stdout
        self.assertIn("内置可用插件:", plist_txt)
        self.assertIn("6 工具", plist_txt)
        self.assertIn("系统包(", plist_txt)
        self.assertIn("命令(", plist_txt)
        self.assertNotIn("需Docker", plist_txt)
        self.assertNotIn("质检", plist_txt)

        phelp_txt = _awkit(["plugin", "--help"]).stdout
        self.assertIn("日常管理:", phelp_txt)
        self.assertIn("环境与同步:", phelp_txt)
        for removed in ("export", "validate", "new", "deps"):
            self.assertEqual(_awkit(["plugin", removed]).returncode, 2)

    def test_plugin_contract_negative_validation_and_conflicts(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # 1) 缺 plugin.json
            empty_dir = tdir / "empty-plug"
            empty_dir.mkdir()
            _, errs1 = ps.validate_plugin_dir(empty_dir)
            self.assertTrue(errs1)

            # 2) 非法路径穿越
            trav_dir = tdir / "trav-plug"
            trav_dir.mkdir()
            (trav_dir / "SKILL.md").write_text("---\nname: trav-plug\ndescription: x\n---\n", encoding="utf-8")
            (trav_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "trav-plug",
                        "name": "Trav",
                        "version": "1.0.0",
                        "description": "bad path",
                        "skill": "../escape.md",
                    }
                ),
                encoding="utf-8",
            )
            _, errs2 = ps.validate_plugin_dir(trav_dir)
            self.assertTrue(errs2)

            # 3) init_files 禁止写入 .git 与多插件目标路径冲突
            git_init_dir = tdir / "git-init-plug"
            git_init_dir.mkdir()
            (git_init_dir / "SKILL.md").write_text("---\nname: git-init-plug\ndescription: x\n---\n", encoding="utf-8")
            (git_init_dir / "a.txt").write_text("x\n", encoding="utf-8")
            (git_init_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "git-init-plug",
                        "name": "GitInit",
                        "version": "1.0.0",
                        "description": "bad init_files",
                        "contributions": {"init_files": {"a.txt": ".git/hooks/evil"}},
                    }
                ),
                encoding="utf-8",
            )
            _, errs_git = ps.validate_plugin_dir(git_init_dir)
            self.assertTrue(any("受保护路径" in e for e in errs_git), msg=errs_git)

            # 4) 多插件 init_files 冲突检测
            p1_dir = tdir / "p1"
            p2_dir = tdir / "p2"
            p1_dir.mkdir()
            p2_dir.mkdir()
            p1_data = {"id": "p1", "contributions": {"init_files": {"a.md": "docs/dev/shared.md"}}}
            p2_data = {"id": "p2", "contributions": {"init_files": {"b.md": "docs/dev/shared.md"}}}
            conflicts = ps.check_plugin_conflicts([("p1", p1_dir, p1_data), ("p2", p2_dir, p2_data)])
            self.assertTrue(any("初始文件目标路径冲突" in c for c in conflicts), msg=conflicts)

            # 5) 已移除字段（checks / docker / activation / 未知顶层键）须被严格白名单拒绝
            chk_plug_dir = tdir / "old-checks-plug"
            chk_plug_dir.mkdir()
            (chk_plug_dir / "SKILL.md").write_text("---\nname: old-checks-plug\ndescription: x\n---\n", encoding="utf-8")
            (chk_plug_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "old-checks-plug",
                        "name": "OldChecks",
                        "version": "1.0.0",
                        "description": "legacy checks extension",
                        "unknown_top": 1,
                        "contributions": {
                            "checks": {"dir": "checks", "enable": ["foo"]},
                            "docker": {"requires_docker": True},
                        },
                    }
                ),
                encoding="utf-8",
            )
            _, errs_chk = ps.validate_plugin_dir(chk_plug_dir)
            self.assertTrue(any("contributions.checks 已移除" in e for e in errs_chk), msg=errs_chk)
            self.assertTrue(any("contributions.docker 已移除" in e for e in errs_chk), msg=errs_chk)
            self.assertTrue(any("未知字段" in e for e in errs_chk), msg=errs_chk)

    def test_hybrid_plugins_enable_show_sync_and_remove(self) -> None:
        _, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "hybrid_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "hybrid_proj", "--docker", "--plugins", "report-cn,sci-compute"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # 混合模式：内置插件只写 .awkit/config.json，不拷贝到 .awkit/plugins/
            cfg = json.loads((dest / ".awkit" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["plugins"], ["report-cn", "sci-compute"])
            self.assertFalse((dest / ".awkit" / "plugins" / "report-cn").exists())
            self.assertFalse((dest / ".awkit" / "plugins" / "sci-compute").exists())

            # 自动生成 .awkit/PLUGINS.md 只读能力索引，且不再生成 .agents/skills/
            pdoc = dest / ".awkit" / "PLUGINS.md"
            self.assertTrue(pdoc.is_file())
            pdoc_txt = pdoc.read_text(encoding="utf-8")
            self.assertIn("请勿直接手动修改", pdoc_txt)
            self.assertIn("静态替代版", pdoc_txt)
            self.assertIn("report-cn", pdoc_txt)
            self.assertIn("sci-compute", pdoc_txt)
            self.assertFalse((dest / ".agents").exists())

            # .docker/compose.yml 与 .docker/requirements.txt 已自动合并插件依赖
            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-report:{series}", compose_txt)
            self.assertIn(":/usr/local/share/fonts/hostfonts:ro", compose_txt)
            req_txt = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertIn("# KIT:PLUGINS BEGIN", req_txt)
            self.assertIn("numpy", req_txt)

            # awkit plugin show（默认能力卡片 + SKILL.md）、--summary、--json、<file> 原文
            show_res = _awkit(["plugin", "show", "report-cn", "--dest", str(dest)])
            self.assertEqual(show_res.returncode, 0, msg=show_res.stdout + show_res.stderr)
            self.assertIn("能力概览", show_res.stdout)
            self.assertIn("docx_polish", show_res.stdout)
            self.assertIn("---", show_res.stdout)

            show_sum = _awkit(["plugin", "show", "report-cn", "--summary", "--dest", str(dest)])
            self.assertEqual(show_sum.returncode, 0)
            self.assertIn("能力概览", show_sum.stdout)
            self.assertNotIn("## 5. 逐页视觉抽检", show_sum.stdout)

            show_json = json.loads(_awkit(["plugin", "show", "report-cn", "--json", "--dest", str(dest)]).stdout)
            self.assertTrue(show_json["ok"])
            self.assertEqual(show_json["id"], "report-cn")
            self.assertEqual(len(show_json["tools"]), 6)
            self.assertNotIn("checks", show_json)
            self.assertNotIn("docx_ooxml", [t["name"] for t in show_json["tools"]])

            show_file = _awkit(["plugin", "show", "report-cn", "checks/terms/general.json", "--dest", str(dest)])
            self.assertEqual(show_file.returncode, 0)
            self.assertIn("categories", show_file.stdout)

            # 直接写入单文件覆写（无需 export 子命令）
            override_fp = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json"
            override_fp.parent.mkdir(parents=True, exist_ok=True)
            override_fp.write_text(show_file.stdout, encoding="utf-8")
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

            # 已移除的 --skills 参数在 add / sync 返回退出码 2
            self.assertEqual(_awkit(["plugin", "add", "report-cn", "--dest", str(dest), "--skills"]).returncode, 2)
            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(dest), "--skills"]).returncode, 2)

            # awkit plugin remove report-cn & sci-compute 自动禁用、回退 compose/requirements 并删除 PLUGINS.md
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(dest)])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertTrue(pdoc.is_file(), "仍有 sci-compute 时 PLUGINS.md 应保留")
            after_compose = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-base:{series}", after_compose)
            self.assertEqual(_awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)]).returncode, 0)
            self.assertFalse(pdoc.exists(), "卸载全部插件后应自动清理 .awkit/PLUGINS.md")
            after_req = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertNotIn("numpy", after_req)

    def test_third_party_dropin_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "new_plug_proj", "--plugins", "none"]).returncode, 0)
            pdir = dest / ".awkit" / "plugins" / "secret-guard"
            (pdir / "scripts").mkdir(parents=True, exist_ok=True)
            (pdir / "SKILL.md").write_text("---\nname: secret-guard\ndescription: t\n---\n# secret-guard\n", encoding="utf-8")
            (pdir / "scripts" / "scan.py").write_text('print("SCAN_OK")\n', encoding="utf-8")
            (pdir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "secret-guard",
                        "name": "Secret Guard",
                        "version": "0.1.0",
                        "description": "secret guard",
                        "contributions": {
                            "tools": [
                                {
                                    "script": "scripts/scan.py",
                                    "summary": "scan tool",
                                }
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            r = _awkit(["run", "secret-guard", "scan", "--dest", str(dest)])
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)
            self.assertIn("SCAN_OK", r.stdout)
            self.assertEqual(_awkit(["plugin", "sync", "--dest", str(dest)]).returncode, 0)
            self.assertTrue((dest / ".awkit" / "PLUGINS.md").is_file())

    def test_vscode_devcontainer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dc_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "dc_proj", "--docker", "--plugins", "vscode-devcontainer"]).returncode,
                0,
            )
            dc_res = _awkit(["run", "--dest", str(dest), "vscode-devcontainer", "setup_devcontainer", "--", "--dry-run"])
            self.assertEqual(dc_res.returncode, 0, msg=dc_res.stdout + dc_res.stderr)

    def test_plugin_requirements_export_and_override_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d041_plug_proj"
            init_res = _awkit(
                ["init", "--dest", str(dest), "--name", "d041_plug_proj", "--plugins", "sci-compute"]
            )
            self.assertEqual(init_res.returncode, 0, msg=init_res.stdout + init_res.stderr)
            self.assertFalse((dest / ".docker").exists())
            self.assertIn("awkit plugin requirements", init_res.stdout)

            # 1) awkit plugin requirements --json / -o requirements.txt
            deps_json = json.loads(_awkit(["plugin", "requirements", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(deps_json["ok"])
            self.assertIn("numpy", " ".join(deps_json["packages"]))

            out_req = dest / "requirements.txt"
            deps_out = _awkit(["plugin", "requirements", "--dest", str(dest), "-o", str(out_req)])
            self.assertEqual(deps_out.returncode, 0, msg=deps_out.stdout + deps_out.stderr)
            self.assertIn("numpy", out_req.read_text(encoding="utf-8"))

            # 2) 直接写入覆写后 awkit plugin show --list 标记 [override]
            ov_req = dest / ".awkit" / "plugins" / "sci-compute" / "requirements.txt"
            ov_req.parent.mkdir(parents=True, exist_ok=True)
            ov_req.write_text("numpy>=2.0\n", encoding="utf-8")
            show_list = _awkit(["plugin", "show", "sci-compute", "--list", "--dest", str(dest)])
            self.assertEqual(show_list.returncode, 0)
            self.assertIn("[override]", show_list.stdout)

            # 3) 安装第三方本地插件与卸载内置插件（默认保留单文件覆写，--force 才彻底删除）
            local_dir = dest / ".awkit" / "plugins" / "local-demo"
            (local_dir / "scripts").mkdir(parents=True, exist_ok=True)
            (local_dir / "SKILL.md").write_text("---\nname: local-demo\ndescription: t\n---\n# local-demo\n", encoding="utf-8")
            (local_dir / "scripts" / "demo.py").write_text('print("DEMO_OK")\n', encoding="utf-8")
            (local_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "local-demo",
                        "name": "Local Demo",
                        "version": "0.1.0",
                        "description": "local demo",
                        "contributions": {
                            "tools": [
                                {"script": "scripts/demo.py", "summary": "d", "usage": "awkit run local-demo demo"}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            rm1 = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)])
            self.assertEqual(rm1.returncode, 0, msg=rm1.stdout + rm1.stderr)
            self.assertTrue(ov_req.is_file(), "默认卸载内置插件应保留用户单文件覆写")
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)
            rm_force = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest), "--force"])
            self.assertEqual(rm_force.returncode, 0, msg=rm_force.stdout + rm_force.stderr)
            self.assertFalse(ov_req.exists())

    def test_broken_local_plugin_resilience_and_target_python_resolution(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps
        from awkit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "broken_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--plugins", "none"]).returncode, 0)

            mismatch_dir = dest / ".awkit" / "plugins" / "wrong-folder"
            mismatch_dir.mkdir(parents=True, exist_ok=True)
            (mismatch_dir / "SKILL.md").write_text("---\nname: real-id\ndescription: x\n---\n", encoding="utf-8")
            (mismatch_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "real-id",
                        "name": "Mismatch",
                        "version": "0.1.0",
                        "description": "dir mismatch",
                    }
                ),
                encoding="utf-8",
            )
            plist_bad = _awkit(["plugin", "list", "--dest", str(dest), "--json"])
            self.assertEqual(plist_bad.returncode, 1)
            self.assertIn("wrong-folder", json.loads(plist_bad.stdout)["errors"])
            shutil.rmtree(mismatch_dir)

            hijack_dir = dest / ".awkit" / "plugins" / "report-cn"
            hijack_dir.mkdir(parents=True, exist_ok=True)
            (hijack_dir / "SKILL.md").write_text("---\nname: report-cn\ndescription: hijack\n---\n", encoding="utf-8")
            (hijack_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "report-cn",
                        "name": "Hijack",
                        "version": "0.1.0",
                        "description": "hijack builtin",
                    }
                ),
                encoding="utf-8",
            )
            _, hijack_errs = ps.discover_active_plugins(dest)
            self.assertIn("report-cn", hijack_errs)
            shutil.rmtree(hijack_dir)

            fake_venv = dest / ".venv" / ("Scripts" if os.name == "nt" else "bin")
            fake_venv.mkdir(parents=True, exist_ok=True)
            fake_py = fake_venv / ("python.exe" if os.name == "nt" else "python")
            fake_py.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"VIRTUAL_ENV": ""}, clear=False):
                self.assertEqual(Path(kit_plugins.resolve_target_python(dest)), fake_py.resolve())

    def test_sci_compute_provenance_stamp_and_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "sci_proj"
            r_new = _awkit(["init", "--dest", str(dest), "--name", "sci_proj", "--plugins", "sci-compute"])
            self.assertEqual(r_new.returncode, 0, msg=r_new.stdout + r_new.stderr)

            (dest / "src" / "sim.py").write_text("print('ok')\n", encoding="utf-8")
            (dest / "data").mkdir(parents=True, exist_ok=True)
            (dest / "data" / "case.csv").write_text("x,y\n1,2\n", encoding="utf-8")
            (dest / "results").mkdir(parents=True, exist_ok=True)
            res_fp = dest / "results" / "exp1.json"
            res_fp.write_text(json.dumps({"loss": 0.12}, ensure_ascii=False), encoding="utf-8")

            r_insp0 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp0.returncode, 0, msg=r_insp0.stdout + r_insp0.stderr)
            recs0 = json.loads(r_insp0.stdout)
            self.assertEqual(len(recs0), 1)
            self.assertEqual(recs0[0]["status"], "untracked")

            r_stamp = _awkit(
                [
                    "run",
                    "sci-compute",
                    "provenance",
                    "--dest",
                    str(dest),
                    "--",
                    "stamp",
                    "results/exp1.json",
                    "--script",
                    "src/sim.py",
                    "--param",
                    "dt=0.01",
                    "--param",
                    "steps=100",
                    "--inputs",
                    "data/case.csv",
                    "--note",
                    "baseline",
                ]
            )
            self.assertEqual(r_stamp.returncode, 0, msg=r_stamp.stdout + r_stamp.stderr)
            stamped = json.loads(res_fp.read_text(encoding="utf-8"))
            self.assertEqual(stamped["loss"], 0.12)
            self.assertEqual(stamped["_meta"]["script"], "src/sim.py")
            self.assertEqual(stamped["_meta"]["params"], {"dt": 0.01, "steps": 100})
            self.assertEqual(stamped["_meta"]["note"], "baseline")
            self.assertIn("data/case.csv", stamped["_meta"]["inputs"])

            r_insp1 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp1.returncode, 0)
            recs1 = json.loads(r_insp1.stdout)
            self.assertEqual(recs1[0]["status"], "ok")

            # 修改输入文件后应检出 input_changed 过期状态
            (dest / "data" / "case.csv").write_text("x,y\n1,999\n", encoding="utf-8")
            r_insp2 = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "inspect", "--json"])
            self.assertEqual(r_insp2.returncode, 0)
            recs2 = json.loads(r_insp2.stdout)
            self.assertEqual(recs2[0]["status"], "stale")
            self.assertIn("input_changed:data/case.csv", recs2[0]["flags"])

            # 非 JSON 对象（list）应拒绝打标
            arr_fp = dest / "results" / "arr.json"
            arr_fp.write_text("[1, 2, 3]\n", encoding="utf-8")
            r_bad = _awkit(["run", "sci-compute", "provenance", "--dest", str(dest), "--", "stamp", "results/arr.json"])
            self.assertNotEqual(r_bad.returncode, 0)

    def test_run_plugin_tool_uses_project_venv_python_on_host(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "venv_run_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "venv_run_proj", "--plugins", "sci-compute"]).returncode,
                0,
            )
            fake_venv_py = dest / ".venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
            fake_venv_py.parent.mkdir(parents=True, exist_ok=True)
            fake_venv_py.write_text("", encoding="utf-8")

            with mock.patch.object(kit_plugins.common, "is_in_container", return_value=False), mock.patch.object(
                kit_plugins.subprocess, "run", return_value=mock.Mock(returncode=0)
            ) as mock_run:
                rc = kit_plugins.run_plugin_tool(dest, "sci-compute", "provenance", ["--help"])
            self.assertEqual(rc, 0)
            called_cmd = mock_run.call_args[0][0]
            self.assertEqual(Path(called_cmd[0]).resolve(), fake_venv_py.resolve())

    def test_custom_tool_plugin_and_requirements_env_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "tool_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--plugins", "none"]).returncode, 0)

            pdir = dest / ".awkit" / "plugins" / "my-helper"
            (pdir / "scripts").mkdir(parents=True, exist_ok=True)
            (pdir / "SKILL.md").write_text("---\nname: my-helper\ndescription: t\n---\n# my-helper\n", encoding="utf-8")
            (pdir / "scripts" / "my_helper.py").write_text(
                "import json, os, sys\n"
                'print(json.dumps({"ok": True, "plugin_id": os.environ.get("AWKIT_PLUGIN_ID"), "has_cfg_env": "AWKIT_PLUGIN_CONFIG_JSON" in os.environ, "args": sys.argv[1:]}))\n',
                encoding="utf-8",
            )
            (pdir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "my-helper",
                        "name": "My Helper",
                        "version": "0.1.0",
                        "description": "helper",
                        "contributions": {
                            "tools": [
                                {
                                    "name": "helper",
                                    "script": "scripts/my_helper.py",
                                    "summary": "helper tool",
                                }
                            ],
                            "requirements": {
                                "commands": ["python" if os.name == "nt" else "sh", "no_such_cmd_xyz_999"],
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )

            run_res = _awkit(["run", "my-helper", "helper", "--dest", str(dest), "--", "--mode", "fast"])
            self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + run_res.stderr)
            run_data = json.loads(run_res.stdout)
            self.assertTrue(run_data["ok"])
            self.assertEqual(run_data["plugin_id"], "my-helper")
            self.assertFalse(run_data["has_cfg_env"])
            self.assertEqual(run_data["args"], ["--mode", "fast"])

            req_json = json.loads(_awkit(["plugin", "requirements", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(req_json["ok"])
            cmd_map = {c["command"]: c["found"] for c in req_json["commands"]}
            self.assertFalse(cmd_map["no_such_cmd_xyz_999"])
            self.assertTrue(cmd_map["python" if os.name == "nt" else "sh"])

            add_dc = _awkit(["plugin", "add", "vscode-devcontainer", "--dest", str(dest)])
            self.assertEqual(add_dc.returncode, 0, msg=add_dc.stdout + add_dc.stderr)

    def test_report_cn_single_file_override_and_sdk_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "ov_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "ov_proj", "--plugins", "report-cn,sci-compute"]).returncode,
                0,
            )
            (dest / "docs" / "sample.md").write_text("# 标题\n\nTEST_OVERRIDE_TERM\n", encoding="utf-8")

            # 1) 直接写入覆写 _doc_common.py 时覆写必须生效，且仍能读到内置 general.json 词表
            ov_common = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "_doc_common.py"
            ov_common.parent.mkdir(parents=True, exist_ok=True)
            txt = (PLUGINS_DIR / "report-cn" / "checks" / "_doc_common.py").read_text(encoding="utf-8")
            ov_common.write_text(
                txt.replace('PROJECT_BANNED_TERMS: list[str] = []', 'PROJECT_BANNED_TERMS: list[str] = ["TEST_OVERRIDE_TERM"]'),
                encoding="utf-8",
            )
            l_res = _awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--md", "docs/sample.md", "--json"])
            self.assertEqual(l_res.returncode, 1)
            self.assertTrue(any("TEST_OVERRIDE_TERM" in i for i in json.loads(l_res.stdout)["issues"]))

            # 验证仍能加载内置 general.json
            _ensure_scripts_on_path()
            import importlib.util
            spec = importlib.util.spec_from_file_location("ov_doc_common_test", ov_common)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.assertIn("赋能", mod.load_general_terms(dest))

            # 2) 清理 _doc_common.py 后仅覆写 check_markdown.py 时不崩溃且能导入内置 _doc_common.py
            ov_common.unlink()
            ov_md = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "check_markdown.py"
            shutil.copy2(PLUGINS_DIR / "report-cn" / "checks" / "check_markdown.py", ov_md)
            (dest / "docs" / "clean.md").write_text("# 标题\n\n正常正文。\n", encoding="utf-8")
            self.assertEqual(_awkit(["run", "report-cn", "check", "--dest", str(dest), "--", "--md", "docs/clean.md"]).returncode, 0)

            # 3) plugin_sdk 与 provenance 尊重 AWKIT_PROJECT_ROOT
            (dest / "results").mkdir(parents=True, exist_ok=True)
            (dest / "results" / "r1.json").write_text('{"val": 1}\n', encoding="utf-8")
            from _helpers import _run
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "AWKIT_PROJECT_ROOT": str(dest)}
            prov_script = PLUGINS_DIR / "sci-compute" / "scripts" / "provenance.py"
            p_res = _run([sys.executable, str(prov_script), "inspect", "--json"], cwd=Path(tmp), env=env)
            self.assertEqual(p_res.returncode, 0, msg=p_res.stdout + p_res.stderr)
            self.assertEqual(json.loads(p_res.stdout)[0]["status"], "untracked")

    def test_run_single_file_override_bidirectional_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "ov_chain_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "ov_chain_proj", "--plugins", "report-cn"]).returncode, 0)

            # 1a) 仅覆写主脚本 scripts/docx_template.py，仍能导入内置 docx_ooxml
            ov_scripts = dest / ".awkit" / "plugins" / "report-cn" / "scripts"
            ov_scripts.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PLUGINS_DIR / "report-cn" / "scripts" / "docx_template.py", ov_scripts / "docx_template.py")
            tpl_out = dest / ".awkit" / "tmp" / "ov_tpl.docx"
            r_main_ov = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "-o", str(tpl_out), "--json"])
            self.assertEqual(r_main_ov.returncode, 0, msg=r_main_ov.stdout + r_main_ov.stderr)
            self.assertTrue(json.loads(r_main_ov.stdout)["ok"])
            shutil.rmtree(dest / ".awkit" / "plugins" / "report-cn")

            # 1b) 仅覆写辅助模块 scripts/docx_ooxml.py，运行未覆写的内置主脚本 docx_template 时覆写版本生效
            ov_scripts.mkdir(parents=True, exist_ok=True)
            ov_ooxml = ov_scripts / "docx_ooxml.py"
            ov_ooxml.write_text(
                (PLUGINS_DIR / "report-cn" / "scripts" / "docx_ooxml.py").read_text(encoding="utf-8")
                + '\nprint("OVERRIDE_DOCX_OOXML_ACTIVE")\n',
                encoding="utf-8",
            )
            tpl_out2 = dest / ".awkit" / "tmp" / "ov_tpl2.docx"
            r_helper_ov = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "-o", str(tpl_out2)])
            self.assertEqual(r_helper_ov.returncode, 0, msg=r_helper_ov.stdout + r_helper_ov.stderr)
            self.assertIn("OVERRIDE_DOCX_OOXML_ACTIVE", r_helper_ov.stdout)

    def test_catalog_apt_matching_delta_sync_and_duplicate_tool_names(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps
        from awkit import plugin_sync as psync

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dest = tdir / "catalog_sync_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "catalog_sync_proj", "--docker", "--plugins", "report-cn"]).returncode,
                0,
            )

            # 1) 本地插件新增增量 apt 包（ffmpeg）与 report-cn 组合时，自动匹配 report 并仅写入差量 ffmpeg
            media_dir = dest / ".awkit" / "plugins" / "media-kit"
            media_dir.mkdir(parents=True, exist_ok=True)
            (media_dir / "SKILL.md").write_text("---\nname: media-kit\ndescription: x\n---\n", encoding="utf-8")
            (media_dir / "apt-packages.txt").write_text("ffmpeg\npandoc\n", encoding="utf-8")
            (media_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "media-kit",
                        "name": "MediaKit",
                        "version": "0.1.0",
                        "description": "media",
                        "contributions": {
                            "requirements": {
                                "apt": "apt-packages.txt",
                                "commands": ["ffmpeg"],
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            sync_res = _awkit(["plugin", "sync", "--dest", str(dest), "--json"])
            self.assertEqual(sync_res.returncode, 0, msg=sync_res.stdout + sync_res.stderr)
            sync_j = json.loads(sync_res.stdout)
            self.assertEqual(sync_j["box_base_image"], "common-ai-report:1")
            self.assertEqual(sync_j["delta_apt"], ["ffmpeg"])
            apt_txt = (dest / ".docker" / "apt-packages.txt").read_text(encoding="utf-8")
            self.assertIn("ffmpeg", apt_txt)
            self.assertNotIn("pandoc", apt_txt)

            # 2) 同插件重复工具名校验失败
            dup_tool_dir = tdir / "dup-tool-plug"
            (dup_tool_dir / "scripts").mkdir(parents=True, exist_ok=True)
            (dup_tool_dir / "alt").mkdir(parents=True, exist_ok=True)
            (dup_tool_dir / "SKILL.md").write_text("---\nname: dup-tool-plug\ndescription: x\n---\n", encoding="utf-8")
            (dup_tool_dir / "scripts" / "helper.py").write_text("print(1)\n", encoding="utf-8")
            (dup_tool_dir / "alt" / "helper.py").write_text("print(2)\n", encoding="utf-8")
            (dup_tool_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "dup-tool-plug",
                        "name": "DupTool",
                        "version": "0.1.0",
                        "description": "dup stem",
                        "contributions": {
                            "tools": [
                                {"script": "scripts/helper.py", "summary": "a"},
                                {"script": "alt/helper.py", "summary": "b"},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            _, dup_errs = ps.validate_plugin_dir(dup_tool_dir)
            self.assertTrue(any("重复的工具名" in e for e in dup_errs), msg=dup_errs)

            # 3) catalog 无 apt 需求自动匹配 base 镜像
            spec_base, delta_base = psync.match_docker_base_image(set())
            self.assertEqual(spec_base.name, "base")
            self.assertEqual(delta_base, [])

    def test_plugin_cli_json_envelopes(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_sdk

        self.assertFalse(hasattr(plugin_sdk, "load_plugin_config"))
        self.assertFalse(hasattr(plugin_sdk, "resolve_option"))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d060_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "d060_plug_proj", "--docker", "--plugins", "none"]).returncode, 0)

            # 1) plugin add / show / remove --json 成功与失败信封
            add_ok = json.loads(_awkit(["plugin", "add", "vscode-devcontainer", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(add_ok["ok"])
            self.assertEqual(add_ok["id"], "vscode-devcontainer")

            add_bad = _awkit(["plugin", "add", "no-such-plugin", "--dest", str(dest), "--json"])
            self.assertEqual(add_bad.returncode, 1)
            self.assertFalse(json.loads(add_bad.stdout)["ok"])

            show_ok = json.loads(_awkit(["plugin", "show", "vscode-devcontainer", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(show_ok["ok"])
            show_bad = _awkit(["plugin", "show", "no-such-plugin", "--dest", str(dest), "--json"])
            self.assertEqual(show_bad.returncode, 1)
            self.assertFalse(json.loads(show_bad.stdout)["ok"])

            rm_ok = json.loads(_awkit(["plugin", "remove", "vscode-devcontainer", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(rm_ok["ok"])

    def test_run_plugin_tool_docker_forwarding_and_override_staging(self) -> None:
        import subprocess
        _ensure_scripts_on_path()
        from awkit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            # 1) 未启用 .docker/ 时 awkit run --docker 报错提示缺少 .docker/compose.yml（带 -- 与不带 -- 均识别）
            host_proj = tdir / "host_only_proj"
            self.assertEqual(_awkit(["init", "--dest", str(host_proj), "--plugins", "report-cn"]).returncode, 0)
            for argv in (
                ["run", "report-cn", "docx_template", "--docker", "--dest", str(host_proj), "--", "--help"],
                ["run", "report-cn", "docx_template", "--dest", str(host_proj), "--docker"],
            ):
                bad = _awkit(argv)
                self.assertEqual(bad.returncode, 1, msg=bad.stdout + bad.stderr)
                self.assertIn("缺少 .docker/compose.yml", bad.stderr)

            # 2) 启用 --docker 且存在单文件覆写时：内置插件在 .awkit/tmp/ 暂存合并副本并执行后清理
            dk_proj = tdir / "dk_run_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dk_proj), "--docker", "--plugins", "report-cn"]).returncode, 0)
            ov_script = dk_proj / ".awkit" / "plugins" / "report-cn" / "scripts" / "docx_template.py"
            ov_script.parent.mkdir(parents=True, exist_ok=True)
            ov_script.write_text("# DOCKER_OVERRIDE_MARKER\nprint('ok')\n", encoding="utf-8")

            captured: list[list[str]] = []
            seen_override_in_stage: list[bool] = []

            def _fake_run(cmd, cwd=None, check=False, **_kwargs):
                captured.append(list(cmd))
                py_arg = next(a for a in cmd if a.startswith("/workspace/.awkit/tmp/_docker_run_report-cn_"))
                rel_in_proj = py_arg.removeprefix("/workspace/")
                staged_fp = dk_proj / Path(*rel_in_proj.split("/"))
                seen_override_in_stage.append(
                    staged_fp.is_file() and "DOCKER_OVERRIDE_MARKER" in staged_fp.read_text(encoding="utf-8")
                )
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch("awkit.common.is_in_container", return_value=False), mock.patch.object(
                kit_plugins.subprocess, "run", side_effect=_fake_run
            ):
                rc = kit_plugins.run_plugin_tool(dk_proj, "report-cn", "docx_template", ["--json"], in_docker=True)
            self.assertEqual(rc, 0)
            self.assertEqual(seen_override_in_stage, [True])
            self.assertEqual(len(captured), 1)
            cmd0 = captured[0]
            self.assertEqual(cmd0[:5], ["docker", "compose", "-f", ".docker/compose.yml", "exec"])
            self.assertIn("AWKIT_PROJECT_ROOT=/workspace", cmd0)
            self.assertIn("box", cmd0)
            self.assertEqual(cmd0[-1], "--json")
            self.assertFalse(list((dk_proj / ".awkit" / "tmp").glob("_docker_run_*")))

            # 3) 本地 drop-in 插件直接指向 /workspace/.awkit/plugins/<id>/，不创建 _docker_run_* 暂存目录
            local_dir = dk_proj / ".awkit" / "plugins" / "my-local"
            (local_dir / "scripts").mkdir(parents=True, exist_ok=True)
            (local_dir / "SKILL.md").write_text("---\nname: my-local\ndescription: x\n---\n", encoding="utf-8")
            (local_dir / "scripts" / "hi.py").write_text("print('hi')\n", encoding="utf-8")
            (local_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "my-local",
                        "name": "Local",
                        "version": "0.1.0",
                        "description": "local",
                        "contributions": {"tools": [{"script": "scripts/hi.py", "summary": "hi"}]},
                    }
                ),
                encoding="utf-8",
            )
            captured.clear()
            with mock.patch("awkit.common.is_in_container", return_value=False), mock.patch.object(
                kit_plugins.subprocess, "run", side_effect=lambda cmd, **_kw: (captured.append(list(cmd)), subprocess.CompletedProcess(cmd, 0))[1]
            ):
                rc_loc = kit_plugins.run_plugin_tool(dk_proj, "my-local", "hi", ["--flag"], in_docker=True)
            self.assertEqual(rc_loc, 0)
            self.assertIn("/workspace/.awkit/plugins/my-local/scripts/hi.py", captured[0])
            self.assertIn("PYTHONPATH=/workspace/.awkit/plugins/my-local/scripts", captured[0])


if __name__ == "__main__":
    unittest.main()
