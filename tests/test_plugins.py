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
            ["remote-docker", "report-cn", "sci-compute", "vscode-devcontainer"],
        )
        self.assertEqual(ps.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in builtin.items()]), [])

        for pid, (pdir, _pdata) in builtin.items():
            val_res = _awkit(["plugin", "validate", str(pdir), "--json"])
            self.assertEqual(val_res.returncode, 0, msg=val_res.stdout + val_res.stderr)
            vdata = json.loads(val_res.stdout)
            self.assertTrue(vdata["ok"])
            self.assertEqual(vdata["id"], pid)
            self.assertEqual(vdata["errors"], [])

    def test_plugin_contract_negative_validation_and_conflicts(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # 1) 缺 plugin.json
            empty_dir = tdir / "empty-plug"
            empty_dir.mkdir()
            bad1 = _awkit(["plugin", "validate", str(empty_dir), "--json"])
            self.assertEqual(bad1.returncode, 1)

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
                        "requires_kit": ">=0.2.0",
                        "description": "bad path",
                        "activation": {"when": "test", "skill": "../escape.md"},
                    }
                ),
                encoding="utf-8",
            )
            bad2 = _awkit(["plugin", "validate", str(trav_dir), "--json"])
            self.assertEqual(bad2.returncode, 1)

            # 3) 多插件 base_image 冲突检测
            p1_dir = tdir / "p1"
            p2_dir = tdir / "p2"
            p1_dir.mkdir()
            p2_dir.mkdir()
            p1_data = {"id": "p1", "contributions": {"docker": {"base_image": "img-a:1"}}}
            p2_data = {"id": "p2", "contributions": {"docker": {"base_image": "img-b:1"}}}
            conflicts = ps.check_plugin_conflicts([("p1", p1_dir, p1_data), ("p2", p2_dir, p2_data)])
            self.assertTrue(any("base_image" in c for c in conflicts), msg=conflicts)

    def test_hybrid_plugins_enable_show_export_sync_and_remove(self) -> None:
        _, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "hybrid_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "hybrid_proj", "--docker", "--plugins", "report-cn,sci-compute"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # 混合模式：内置插件只写 .awkit/config.json，不拷贝到 .awkit/plugins/
            cfg = json.loads((dest / ".awkit" / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["enabled_plugins"], ["report-cn", "sci-compute"])
            self.assertFalse((dest / ".awkit" / "plugins" / "report-cn").exists())
            self.assertFalse((dest / ".awkit" / "plugins" / "sci-compute").exists())

            # 默认不生成 .agents/skills/
            self.assertFalse((dest / ".agents" / "skills" / "report-cn" / "SKILL.md").exists())

            # .docker/compose.yml 与 .docker/requirements.txt 已自动合并插件依赖
            compose_txt = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-report:{series}", compose_txt)
            self.assertIn(":/usr/local/share/fonts/hostfonts:ro", compose_txt)
            req_txt = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertIn("# KIT:PLUGINS BEGIN", req_txt)
            self.assertIn("numpy", req_txt)

            # awkit plugin show / export
            show_res = _awkit(["plugin", "show", "report-cn", "--dest", str(dest)])
            self.assertEqual(show_res.returncode, 0, msg=show_res.stdout + show_res.stderr)
            self.assertIn("report-cn", show_res.stdout)

            exp_res = _awkit(["plugin", "export", "report-cn", "checks/terms/general.json", "--dest", str(dest)])
            self.assertEqual(exp_res.returncode, 0, msg=exp_res.stdout + exp_res.stderr)
            override_fp = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json"
            self.assertTrue(override_fp.is_file())
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)

            # awkit plugin sync --skills 按需导出技能存根
            sync_skills_res = _awkit(["plugin", "sync", "--dest", str(dest), "--skills"])
            self.assertEqual(sync_skills_res.returncode, 0, msg=sync_skills_res.stdout + sync_skills_res.stderr)
            self.assertTrue((dest / ".agents" / "skills" / "report-cn" / "SKILL.md").is_file())

            # awkit plugin remove report-cn & sci-compute 自动禁用并回退 compose 与 requirements.txt
            rm_res = _awkit(["plugin", "remove", "report-cn", "--dest", str(dest)])
            self.assertEqual(rm_res.returncode, 0, msg=rm_res.stdout + rm_res.stderr)
            self.assertFalse((dest / ".agents" / "skills" / "report-cn").exists())
            after_compose = (dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn(f"BASE_IMAGE: common-ai-base:{series}", after_compose)
            self.assertEqual(_awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)]).returncode, 0)
            after_req = (dest / ".docker" / "requirements.txt").read_text(encoding="utf-8")
            self.assertNotIn("numpy", after_req)

    def test_third_party_dropin_and_plugin_new(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "new_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "new_plug_proj", "--plugins", "none"]).returncode, 0)
            new_res = _awkit(
                [
                    "plugin",
                    "new",
                    "secret-guard",
                    "--dest",
                    str(dest),
                    "--with-check",
                    "--with-docker",
                    "--install",
                ]
            )
            self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
            self.assertTrue((dest / ".awkit" / "plugins" / "secret-guard" / "plugin.json").is_file())
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--only", "secret_guard"]).returncode, 0)

    def test_remote_docker_and_vscode_devcontainer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "remote_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "remote_proj", "--docker", "--plugins", "remote-docker,vscode-devcontainer"]).returncode,
                0,
            )
            env_p = dest / ".docker" / ".env"
            env_p.write_text(
                env_p.read_text(encoding="utf-8") + "\nDOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\nREMOTE_PROJECT_DIR=/data/proj\n",
                encoding="utf-8",
            )
            rd_res = _awkit(["run", "--dest", str(dest), "remote-docker", "remote_docker", "--", "status", "--dry-run"])
            self.assertEqual(rd_res.returncode, 0, msg=rd_res.stdout + rd_res.stderr)
            self.assertIn("gpu-box", rd_res.stdout)

            dc_res = _awkit(["run", "--dest", str(dest), "vscode-devcontainer", "setup_devcontainer", "--", "--dry-run"])
            self.assertEqual(dc_res.returncode, 0, msg=dc_res.stdout + dc_res.stderr)

    def test_plugin_deps_override_list_and_broken_plugin_resilience(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugins as kit_plugins

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d041_plug_proj"
            init_res = _awkit(
                ["init", "--dest", str(dest), "--name", "d041_plug_proj", "--plugins", "sci-compute"]
            )
            self.assertEqual(init_res.returncode, 0, msg=init_res.stdout + init_res.stderr)
            self.assertFalse((dest / ".docker").exists())
            self.assertIn("awkit plugin deps", init_res.stdout)

            # 1) awkit plugin deps --json / -o requirements.txt
            deps_json = json.loads(_awkit(["plugin", "deps", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(deps_json["ok"])
            self.assertIn("numpy", " ".join(deps_json["packages"]))

            out_req = dest / "requirements.txt"
            deps_out = _awkit(["plugin", "deps", "--dest", str(dest), "-o", str(out_req)])
            self.assertEqual(deps_out.returncode, 0, msg=deps_out.stdout + deps_out.stderr)
            self.assertIn("numpy", out_req.read_text(encoding="utf-8"))

            # 2) awkit plugin show --list 标记 [override]
            self.assertEqual(_awkit(["plugin", "export", "sci-compute", "requirements.txt", "--dest", str(dest)]).returncode, 0)
            show_list = _awkit(["plugin", "show", "sci-compute", "--list", "--dest", str(dest)])
            self.assertEqual(show_list.returncode, 0)
            self.assertIn("[override]", show_list.stdout)

            # 3) 安装第三方本地插件与卸载内置插件（默认保留单文件覆写，--force 才彻底删除）
            new_local = _awkit(["plugin", "new", "local-demo", "--dest", str(dest), "--with-check", "--install"])
            self.assertEqual(new_local.returncode, 0, msg=new_local.stdout + new_local.stderr)

            ov_req = dest / ".awkit" / "plugins" / "sci-compute" / "requirements.txt"
            ov_req.write_text("numpy>=2.0\n", encoding="utf-8")
            rm1 = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest)])
            self.assertEqual(rm1.returncode, 0, msg=rm1.stdout + rm1.stderr)
            self.assertTrue(ov_req.is_file(), "默认卸载内置插件应保留用户单文件覆写")
            self.assertEqual(_awkit(["lint", "--dest", str(dest)]).returncode, 0)
            rm_force = _awkit(["plugin", "remove", "sci-compute", "--dest", str(dest), "--force"])
            self.assertEqual(rm_force.returncode, 0, msg=rm_force.stdout + rm_force.stderr)
            self.assertFalse(ov_req.exists())

            # 4) 损坏插件 / 目录名与 id 不一致 / 抢注未启用内置插件 ID 时，plugin list 不崩溃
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
                        "requires_kit": ">=0.2.0",
                        "description": "dir mismatch",
                        "activation": {"when": "test", "skill": "SKILL.md"},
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
                        "requires_kit": ">=0.2.0",
                        "description": "hijack builtin",
                        "activation": {"when": "test", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            _, hijack_errs = kit_plugins.discover_active_plugins(dest)
            self.assertIn("report-cn", hijack_errs)
            shutil.rmtree(hijack_dir)

            # 5) 双插件同名辅助模块隔离 + run(ctx) 内延迟导入不崩溃
            for idx, pid in ((1, "plug-alpha"), (2, "plug-beta")):
                pdir = dest / ".awkit" / "plugins" / pid
                (pdir / "checks").mkdir(parents=True, exist_ok=True)
                (pdir / "scripts").mkdir(parents=True, exist_ok=True)
                (pdir / "SKILL.md").write_text(f"---\nname: {pid}\ndescription: t\n---\n", encoding="utf-8")
                (pdir / "scripts" / "shared_helper.py").write_text(f'TAG = "VAL_{idx}"\n', encoding="utf-8")
                (pdir / "checks" / f"check_{idx}.py").write_text(
                    f'from awkit.lint_checks import LintContext\n'
                    f'NAME = "chk_{idx}"\n'
                    f'DESCRIPTION = "lazy sibling import"\n'
                    f'def run(ctx: LintContext):\n'
                    f'    import shared_helper\n'
                    f'    return [], [shared_helper.TAG]\n',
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
                            "description": "isolation test",
                            "activation": {"when": "test", "skill": "SKILL.md"},
                            "contributions": {"checks": {"dir": "checks", "enable": [f"chk_{idx}"]}},
                        }
                    ),
                    encoding="utf-8",
                )
            lint_iso = _awkit(["lint", "--dest", str(dest), "--only", "chk_1,chk_2", "--json"])
            self.assertEqual(lint_iso.returncode, 0, msg=lint_iso.stdout + lint_iso.stderr)
            iso_warns = json.loads(lint_iso.stdout)["warnings"]
            self.assertEqual(sorted(iso_warns), ["VAL_1", "VAL_2"])

            # 6) resolve_target_python 优先识别 $VIRTUAL_ENV 与 <dest>/.venv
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

    def test_plugin_new_with_tool_and_requires_docker_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "tool_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--plugins", "none"]).returncode, 0)

            new_res = _awkit(
                [
                    "plugin",
                    "new",
                    "my-helper",
                    "--dest",
                    str(dest),
                    "--with-check",
                    "--with-tool",
                    "--install",
                ]
            )
            self.assertEqual(new_res.returncode, 0, msg=new_res.stdout + new_res.stderr)
            pdir = dest / ".awkit" / "plugins" / "my-helper"
            self.assertTrue((pdir / "scripts" / "my_helper.py").is_file())
            self.assertEqual(_awkit(["plugin", "validate", str(pdir)]).returncode, 0)

            cfg_p = dest / ".awkit" / "config.json"
            cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
            cfg["plugins"] = {"my-helper": {"mode": "fast"}}
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            run_res = _awkit(["run", "my-helper", "my_helper", "--dest", str(dest), "--", "--json"])
            self.assertEqual(run_res.returncode, 0, msg=run_res.stdout + run_res.stderr)
            run_data = json.loads(run_res.stdout)
            self.assertTrue(run_data["ok"])
            self.assertEqual(run_data["config"], {"mode": "fast"})

            # 声明式 requires_docker 在纯本机模式 add 时触发容器编排提示
            add_rd = _awkit(["plugin", "add", "remote-docker", "--dest", str(dest)])
            self.assertEqual(add_rd.returncode, 0, msg=add_rd.stdout + add_rd.stderr)
            self.assertIn("awkit docker init", add_rd.stdout)

    def test_report_cn_single_file_override_and_sdk_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "ov_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(dest), "--name", "ov_proj", "--plugins", "report-cn,sci-compute"]).returncode,
                0,
            )
            (dest / "docs" / "sample.md").write_text("# 标题\n\nTEST_OVERRIDE_TERM\n", encoding="utf-8")

            # 1) 仅导出 _doc_common.py 时覆写必须生效，且仍能读到内置 general.json 词表
            self.assertEqual(_awkit(["plugin", "export", "report-cn", "checks/_doc_common.py", "--dest", str(dest)]).returncode, 0)
            ov_common = dest / ".awkit" / "plugins" / "report-cn" / "checks" / "_doc_common.py"
            txt = ov_common.read_text(encoding="utf-8")
            ov_common.write_text(
                txt.replace('PROJECT_BANNED_TERMS: list[str] = []', 'PROJECT_BANNED_TERMS: list[str] = ["TEST_OVERRIDE_TERM"]'),
                encoding="utf-8",
            )
            l_res = _awkit(["lint", "--dest", str(dest), "--md", "docs/sample.md", "--json"])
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

            # 2) 清理 _doc_common.py 后仅导出 check_markdown.py 时不崩溃且能导入内置 _doc_common.py
            ov_common.unlink()
            self.assertEqual(_awkit(["plugin", "export", "report-cn", "checks/check_markdown.py", "--dest", str(dest)]).returncode, 0)
            (dest / "docs" / "clean.md").write_text("# 标题\n\n正常正文。\n", encoding="utf-8")
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--md", "docs/clean.md"]).returncode, 0)

            # 3) plugin_sdk 与 provenance 尊重 AWKIT_PROJECT_ROOT
            (dest / "results").mkdir(parents=True, exist_ok=True)
            (dest / "results" / "r1.json").write_text('{"val": 1}\n', encoding="utf-8")
            from _helpers import _run
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "AWKIT_PROJECT_ROOT": str(dest)}
            prov_script = PLUGINS_DIR / "sci-compute" / "scripts" / "provenance.py"
            p_res = _run([sys.executable, str(prov_script), "inspect", "--json"], cwd=Path(tmp), env=env)
            self.assertEqual(p_res.returncode, 0, msg=p_res.stdout + p_res.stderr)
            self.assertEqual(json.loads(p_res.stdout)[0]["status"], "untracked")

    def test_d059_run_override_chain_export_guard_requires_kit_and_base_from(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_schema as ps
        from awkit import plugin_sync as psync

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            dest = tdir / "d059_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "d059_plug_proj", "--plugins", "report-cn"]).returncode, 0)

            # 1) 禁止导出内置插件的 plugin.json
            bad_exp = _awkit(["plugin", "export", "report-cn", "plugin.json", "--dest", str(dest)])
            self.assertNotEqual(bad_exp.returncode, 0)
            self.assertFalse((dest / ".awkit" / "plugins" / "report-cn" / "plugin.json").exists())

            # 2) awkit run 单文件覆写双向验证：
            # 2a) 仅导出主脚本 scripts/docx_template.py，仍能导入内置 docx_ooxml
            self.assertEqual(_awkit(["plugin", "export", "report-cn", "scripts/docx_template.py", "--dest", str(dest)]).returncode, 0)
            tpl_out = dest / ".awkit" / "tmp" / "ov_tpl.docx"
            r_main_ov = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "-o", str(tpl_out), "--json"])
            self.assertEqual(r_main_ov.returncode, 0, msg=r_main_ov.stdout + r_main_ov.stderr)
            self.assertTrue(json.loads(r_main_ov.stdout)["ok"])
            shutil.rmtree(dest / ".awkit" / "plugins" / "report-cn")

            # 2b) 仅覆写辅助模块 scripts/docx_ooxml.py，运行未覆写的内置主脚本 docx_template 时覆写版本生效
            self.assertEqual(_awkit(["plugin", "export", "report-cn", "scripts/docx_ooxml.py", "--dest", str(dest)]).returncode, 0)
            ov_ooxml = dest / ".awkit" / "plugins" / "report-cn" / "scripts" / "docx_ooxml.py"
            ov_ooxml.write_text(
                ov_ooxml.read_text(encoding="utf-8") + '\nprint("OVERRIDE_DOCX_OOXML_ACTIVE")\n',
                encoding="utf-8",
            )
            tpl_out2 = dest / ".awkit" / "tmp" / "ov_tpl2.docx"
            r_helper_ov = _awkit(["run", "report-cn", "docx_template", "--dest", str(dest), "--", "-o", str(tpl_out2)])
            self.assertEqual(r_helper_ov.returncode, 0, msg=r_helper_ov.stdout + r_helper_ov.stderr)
            self.assertIn("OVERRIDE_DOCX_OOXML_ACTIVE", r_helper_ov.stdout)
            shutil.rmtree(dest / ".awkit" / "plugins" / "report-cn")

            # 3) 不满足 requires_kit 的本地插件在 brief / lint / docker list 均 fail-closed 返回 1
            fut_dir = dest / ".awkit" / "plugins" / "future-plug"
            fut_dir.mkdir(parents=True, exist_ok=True)
            (fut_dir / "SKILL.md").write_text("---\nname: future-plug\ndescription: x\n---\n", encoding="utf-8")
            (fut_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": "future-plug",
                        "name": "Future",
                        "version": "0.1.0",
                        "requires_kit": ">=9.9.0",
                        "description": "future kit",
                        "activation": {"when": "t", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["brief", "--dest", str(dest), "--json"]).returncode, 1)
            self.assertEqual(_awkit(["lint", "--dest", str(dest), "--json"]).returncode, 1)
            self.assertEqual(_awkit(["docker", "list", "--dest", str(dest), "--json"]).returncode, 1)
            shutil.rmtree(fut_dir)

            # 4) 同插件重复工具 stem 校验失败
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
                        "requires_kit": ">=0.2.0",
                        "description": "dup stem",
                        "activation": {"when": "t", "skill": "SKILL.md"},
                        "contributions": {
                            "tools": [
                                {"scenario": "a", "script": "scripts/helper.py", "summary": "a", "usage": "u1"},
                                {"scenario": "b", "script": "alt/helper.py", "summary": "b", "usage": "u2"},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            val_dup = _awkit(["plugin", "validate", str(dup_tool_dir), "--json"])
            self.assertEqual(val_dup.returncode, 1)
            self.assertTrue(any("重复的工具名" in e for e in json.loads(val_dup.stdout)["errors"]))

            # 5) base_from 线性派生链不报冲突，且 expected_box_base_image 选中叶子镜像
            p1_dir = tdir / "p1"
            p2_dir = tdir / "p2"
            p1_dir.mkdir()
            p2_dir.mkdir()
            p1_data = {"id": "p1", "contributions": {"docker": {"base_image": "img-p1:1", "base_from": "base"}}}
            p2_data = {"id": "p2", "contributions": {"docker": {"base_image": "img-p2:1", "base_from": "p1"}}}
            self.assertEqual(ps.check_plugin_conflicts([("p1", p1_dir, p1_data), ("p2", p2_dir, p2_data)]), [])
            self.assertEqual(
                psync.expected_box_base_image({"p1": (p1_dir, p1_data), "p2": (p2_dir, p2_data)}),
                "img-p2:1",
            )

    def test_d060_sdk_resolve_option_remote_docker_and_plugin_json_envelopes(self) -> None:
        _ensure_scripts_on_path()
        from awkit import plugin_sdk

        self.assertEqual(plugin_sdk.resolve_option("cli", {"k": "cfg"}, "k", default="def"), "cli")
        self.assertEqual(plugin_sdk.resolve_option(None, {"k": "cfg"}, "missing", "k", default="def"), "cfg")
        self.assertEqual(plugin_sdk.resolve_option(None, {}, "k", default="def"), "def")

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "d060_plug_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "d060_plug_proj", "--docker", "--plugins", "none"]).returncode, 0)

            # 1) plugin add / export / remove / new --json 成功与失败信封
            add_ok = json.loads(_awkit(["plugin", "add", "remote-docker", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(add_ok["ok"])
            self.assertEqual(add_ok["id"], "remote-docker")

            add_bad = _awkit(["plugin", "add", "no-such-plugin", "--dest", str(dest), "--json"])
            self.assertEqual(add_bad.returncode, 1)
            self.assertFalse(json.loads(add_bad.stdout)["ok"])

            exp_ok = json.loads(_awkit(["plugin", "export", "remote-docker", "SKILL.md", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(exp_ok["ok"])
            exp_bad = _awkit(["plugin", "export", "remote-docker", "plugin.json", "--dest", str(dest), "--json"])
            self.assertEqual(exp_bad.returncode, 1)
            self.assertFalse(json.loads(exp_bad.stdout)["ok"])

            new_ok = json.loads(_awkit(["plugin", "new", "json-plug", "--dest", str(dest), "--with-tool", "--install", "--json"]).stdout)
            self.assertTrue(new_ok["ok"])
            self.assertEqual(new_ok["plugin_id"], "json-plug")

            rm_ok = json.loads(_awkit(["plugin", "remove", "json-plug", "--dest", str(dest), "--json"]).stdout)
            self.assertTrue(rm_ok["ok"])

            # 2) remote_docker --dest / -o / --dry-run --json
            (dest / ".docker" / ".env").write_text(
                "DOCKER_TARGET=remote-ssh\nREMOTE_SSH_HOST=gpu-box\nREMOTE_PROJECT_DIR=/data/proj\n",
                encoding="utf-8",
            )
            rd_st = _awkit(["run", "remote-docker", "remote_docker", "--dest", str(dest), "--", "status", "--dest", str(dest), "--dry-run", "--json"])
            self.assertEqual(rd_st.returncode, 0, msg=rd_st.stdout + rd_st.stderr)
            st_j = json.loads(rd_st.stdout)
            self.assertTrue(st_j["ok"])
            self.assertTrue(st_j["dry_run"])
            self.assertEqual(st_j["subcmd"], "status")

            rd_fetch = _awkit(["run", "remote-docker", "remote_docker", "--dest", str(dest), "--", "fetch", "docs/fig.png", "-o", "preview/fig.png", "--dest", str(dest), "--dry-run", "--json"])
            self.assertEqual(rd_fetch.returncode, 0, msg=rd_fetch.stdout + rd_fetch.stderr)
            ft_j = json.loads(rd_fetch.stdout)
            self.assertTrue(ft_j["ok"])
            self.assertIn("preview", ft_j["local_dst"])


if __name__ == "__main__":
    unittest.main()
