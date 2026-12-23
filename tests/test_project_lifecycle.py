#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目初始化、--archive-existing、--git、向上寻根、docker build、wheel 打包与 CLI 回归测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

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
        from awkit import plugin_schema as ps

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
        self.assertEqual(kit_common.COMPOSE_REL, ".docker/compose.yml")
        self.assertEqual(kit_common.DOCKER_ENV_REL, ".docker/.env")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".docker" / ".env"
            env_path.parent.mkdir(parents=True, exist_ok=True)
            env_path.write_text('\ufeffAPT_MIRROR="example.org"\nHOST_FONTS_DIR=\'old\'\n', encoding="utf-8")
            parsed = kit_common.read_docker_env(root)
            self.assertEqual(parsed["APT_MIRROR"], "example.org")
            self.assertEqual(parsed["HOST_FONTS_DIR"], "old")

            kit_common.write_docker_env(root, fonts_dir="D:/Fonts", uid_gid=(1000, 1000))
            env_data = kit_common.read_docker_env(root)
            self.assertEqual(env_data["APT_MIRROR"], "example.org")
            self.assertEqual(env_data["HOST_FONTS_DIR"], "D:/Fonts")
            self.assertEqual(env_data["HOST_UID"], "1000")
            self.assertEqual(env_data["HOST_GID"], "1000")
            self.assertIsNotNone(ps.PLUGIN_ID_RE)

    def test_create_project_base_only_and_docker_opt_in_e2e(self) -> None:
        _, series = _tpl_version_and_series()
        with tempfile.TemporaryDirectory() as tmp:
            # 1) 默认纯本机模式（纯净底座，无 .docker/、无 manifest.json）
            dest = Path(tmp) / "base_proj"
            res = _awkit(["init", "--dest", str(dest), "--name", "base_proj", "--plugins", "none"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            root_files = {p.name for p in dest.iterdir() if p.is_file()}
            self.assertEqual(root_files, {".gitattributes", ".gitignore", "AGENTS.md", "README.md"})
            self.assertFalse((dest / "ai_src").exists())
            self.assertFalse((dest / "ai_docs").exists())
            self.assertFalse((dest / ".docker").exists())
            self.assertFalse((dest / ".agents").exists())
            self.assertFalse((dest / ".awkit" / "manifest.json").exists())
            self.assertTrue((dest / ".awkit" / "config.json").is_file())
            decisions_p = dest / "docs" / "dev" / "decisions.md"
            self.assertTrue(decisions_p.is_file())
            decisions_txt = decisions_p.read_text(encoding="utf-8")
            for marker in ("状态取值", "单条 ≤ 15 行", "当前生效速查", "<!-- 标准格式与示例", "## D001 初始化项目骨架"):
                self.assertIn(marker, decisions_txt)

            for fp in dest.rglob("*"):
                if fp.is_file() and "__pycache__" not in fp.parts:
                    self.assertFalse(PLACEHOLDER_RE.search(fp.read_text(encoding="utf-8", errors="ignore")))

            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

            # 2) --docker 显式启用容器模式 + --git（仅 git init，不安装 pre-commit）
            docker_dest = Path(tmp) / "docker_proj"
            d_res = _awkit(["init", "--dest", str(docker_dest), "--name", "docker_proj", "--docker", "--git", "--plugins", "sci-compute"])
            self.assertEqual(d_res.returncode, 0, msg=d_res.stdout + d_res.stderr)
            self.assertTrue((docker_dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((docker_dest / ".docker" / "README.md").is_file())
            self.assertTrue((docker_dest / ".docker" / ".env").is_file())
            self.assertIn("numpy", (docker_dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            self.assertFalse((docker_dest / ".awkit" / "plugins").exists())
            self.assertFalse((docker_dest / ".awkit" / "scripts").exists())
            self.assertFalse((docker_dest / ".awkit" / "tasks").exists())
            self.assertFalse((docker_dest / ".awkit" / "manifest.json").exists())
            self.assertTrue((docker_dest / ".git").is_dir())
            self.assertFalse((docker_dest / ".git" / "hooks" / "pre-commit").exists())
            self.assertEqual(_awkit(["check", "--dest", str(docker_dest)]).returncode, 0)

            # 3) 已有纯本机项目通过 awkit docker init 按需补装 .docker/ 并同步已启用插件
            late_dest = Path(tmp) / "late_docker_proj"
            l_res = _awkit(["init", "--dest", str(late_dest), "--name", "late_docker_proj", "--plugins", "report-cn,sci-compute"])
            self.assertEqual(l_res.returncode, 0, msg=l_res.stdout + l_res.stderr)
            self.assertFalse((late_dest / ".docker").exists())

            di_res = _awkit(["docker", "init", "--dest", str(late_dest), "--devcontainer"])
            self.assertEqual(di_res.returncode, 0, msg=di_res.stdout + di_res.stderr)
            self.assertTrue((late_dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((late_dest / ".docker" / ".env").is_file())
            self.assertTrue((late_dest / ".devcontainer" / "devcontainer.json").is_file())
            compose_txt = (late_dest / ".docker" / "compose.yml").read_text(encoding="utf-8")
            self.assertIn("name: ${COMPOSE_PROJECT_NAME:-late_docker_proj}", compose_txt)
            self.assertIn(f"BASE_IMAGE: common-ai-report:{series}", compose_txt)
            self.assertIn("numpy", (late_dest / ".docker" / "requirements.txt").read_text(encoding="utf-8"))
            for fp in (late_dest / ".docker").rglob("*"):
                if fp.is_file():
                    self.assertFalse(PLACEHOLDER_RE.search(fp.read_text(encoding="utf-8", errors="ignore")))

            # 无 --force 时拒绝覆盖已有 .docker/；--force 覆盖并保留 .docker/.env 用户配置
            dup_res = _awkit(["docker", "init", "--dest", str(late_dest)])
            self.assertNotEqual(dup_res.returncode, 0)
            env_p = late_dest / ".docker" / ".env"
            env_p.write_text(env_p.read_text(encoding="utf-8") + "\nAPT_MIRROR=custom.mirror.example\n", encoding="utf-8")
            force_res = _awkit(["docker", "init", "--dest", str(late_dest), "--force"])
            self.assertEqual(force_res.returncode, 0, msg=force_res.stdout + force_res.stderr)
            self.assertIn("APT_MIRROR=custom.mirror.example", env_p.read_text(encoding="utf-8"))

    def test_create_project_archive_existing_and_bridges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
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
                    "sci-compute",
                    "--bridges",
                    "claude",
                    "--devcontainer",
                    "--archive-existing",
                ]
            )
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            self.assertTrue((exist_dest / ".git").is_dir())
            self.assertTrue((exist_dest / "legacy" / "old_script.py").is_file())
            self.assertTrue((exist_dest / "CLAUDE.md").is_file())
            self.assertTrue((exist_dest / ".docker" / "compose.yml").is_file())
            self.assertTrue((exist_dest / ".devcontainer" / "devcontainer.json").is_file())

            # --in-place 与 --archive-existing 互斥；--in-place 原位补齐不覆盖已有文件
            both_bad = _awkit(
                ["init", "--dest", str(exist_dest), "--name", "existing_proj", "--in-place", "--archive-existing"]
            )
            self.assertEqual(both_bad.returncode, 1)

            inplace_dest = Path(tmp) / "inplace_proj"
            (inplace_dest / "src").mkdir(parents=True, exist_ok=True)
            (inplace_dest / "README.md").write_text("# My Existing Project\n", encoding="utf-8")
            (inplace_dest / "src" / "existing.py").write_text("TAG = '{{PROJECT_NAME}}'\n", encoding="utf-8")
            inp_res = _awkit(
                ["init", "--dest", str(inplace_dest), "--name", "inplace_proj", "--in-place", "--plugins", "all"]
            )
            self.assertEqual(inp_res.returncode, 0, msg=inp_res.stdout + inp_res.stderr)
            self.assertFalse((inplace_dest / "legacy").exists())
            self.assertEqual((inplace_dest / "README.md").read_text(encoding="utf-8"), "# My Existing Project\n")
            self.assertEqual((inplace_dest / "src" / "existing.py").read_text(encoding="utf-8"), "TAG = '{{PROJECT_NAME}}'\n")
            self.assertTrue((inplace_dest / "AGENTS.md").is_file())
            self.assertTrue((inplace_dest / ".gitattributes").is_file())
            self.assertTrue((inplace_dest / ".gitignore").is_file())
            self.assertTrue((inplace_dest / ".awkit" / "config.json").is_file())
            self.assertTrue((inplace_dest / "docs" / "dev" / "decisions.md").is_file())
            self.assertIn("remote-docker", inp_res.stdout)
            self.assertIn("vscode-devcontainer", inp_res.stdout)

            # Dockerfile.dockerignore 与 Dockerfile 自动合并根目录 requirements.txt
            _ensure_scripts_on_path()
            from awkit import common as kit_common
            dignore = (kit_common.DOCKER_PROJECT_TEMPLATE_DIR / "Dockerfile.dockerignore").read_text(encoding="utf-8")
            dfile = (kit_common.DOCKER_PROJECT_TEMPLATE_DIR / "Dockerfile").read_text(encoding="utf-8")
            self.assertIn("!requirements.txt", dignore)
            self.assertIn("/tmp/kit-ctx/requirements.txt", dfile)

    def test_awkit_cli_docker_images_and_upward_dest(self) -> None:
        pp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8-sig"))
        expected_ver = str(pp["project"]["version"])
        ver_res = _awkit(["--version"])
        self.assertEqual(ver_res.returncode, 0)
        self.assertIn(expected_ver, ver_res.stdout)

        # CLI 顶层仅保留 6 项命令
        help_res = _awkit(["--help"])
        self.assertEqual(help_res.returncode, 0)
        for removed in ("upgrade", "scan", "doctor", "hook"):
            self.assertEqual(_awkit([removed]).returncode, 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p2 = root / "proj_two"
            self.assertEqual(_awkit(["init", "--dest", str(p2), "--name", "proj_two", "--plugins", "report-cn"]).returncode, 0)

            imgs_res = _awkit(["docker", "list", "--dest", str(p2), "--json"])
            self.assertEqual(imgs_res.returncode, 0, msg=imgs_res.stdout + imgs_res.stderr)
            names = {item["name"] for item in json.loads(imgs_res.stdout)["images"]}
            self.assertEqual(names, {"base", "report-cn"})

            dry_build = _awkit(["docker", "build", "--dest", str(p2), "--dry-run"])
            self.assertEqual(dry_build.returncode, 0, msg=dry_build.stdout + dry_build.stderr)
            self.assertIn("docker build", dry_build.stdout)

            # 子目录向上自动定位 .awkit/ 项目根
            nested_dir = p2 / "src" / "sub"
            nested_dir.mkdir(parents=True, exist_ok=True)
            b_sub = _awkit(["brief", "--json"], cwd=nested_dir)
            self.assertEqual(b_sub.returncode, 0, msg=b_sub.stdout + b_sub.stderr)
            self.assertEqual(Path(json.loads(b_sub.stdout)["root"]).resolve(), p2.resolve())
            self.assertEqual(_awkit(["check"], cwd=nested_dir).returncode, 0)

            ig_tmpl = subprocess.run(["git", "init"], cwd=str(p2), check=False, capture_output=True)
            self.assertEqual(ig_tmpl.returncode, 0)
            self.assertNotEqual(
                subprocess.run(["git", "check-ignore", "-q", "src/tmpl_loader.py"], cwd=str(p2), check=False).returncode,
                0,
                "src/tmpl_*.py 不得被 .gitignore 误伤忽略",
            )
            self.assertEqual(
                subprocess.run(["git", "check-ignore", "-q", "tmp_scratch.log"], cwd=str(p2), check=False).returncode,
                0,
                "tmp_* 临时文件应被 .gitignore 忽略",
            )

    def test_wheel_bundling_run_flags_overrides_and_remote_tmp(self) -> None:
        _ensure_scripts_on_path()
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
            self.assertIn("awkit/docker_base/project_template/compose.yml", names)
            self.assertIn("awkit/docker_base/project_template/Dockerfile", names)
            self.assertFalse(any(n.startswith("awkit/_bundled/template/.docker/") for n in names))
            self.assertIn("awkit/_bundled/template/.gitattributes", names)
            self.assertIn("awkit/_bundled/template/AGENTS.md", names)
            self.assertIn("awkit/_bundled/plugins/report-cn/plugin.json", names)
            self.assertIn("awkit/_bundled/plugins/report-cn/技术报告写作与自检规范.md", names)
            self.assertFalse(any("plugins/report-cn/specs/" in n for n in names))
            self.assertTrue(any(n.endswith(".dist-info/METADATA") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/WHEEL") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/entry_points.txt") for n in names))
            self.assertTrue(any(n.endswith(".dist-info/RECORD") for n in names))

            # 2) awkit run --dest 置于 <plugin> <tool> 之后（含带 -- 与省略 --）
            proj = tmp_dir / "cli_polish_proj"
            self.assertEqual(
                _awkit(["init", "--dest", str(proj), "--name", "cli_polish_proj", "--docker", "--plugins", "report-cn,sci-compute,remote-docker"]).returncode,
                0,
            )
            r1 = _awkit(["run", "report-cn", "docx_ooxml", "--dest", str(proj), "--", "--help"])
            self.assertEqual(r1.returncode, 0, msg=r1.stdout + r1.stderr)
            r2 = _awkit(["run", "report-cn", "docx_ooxml", "--dest", str(proj), "--help"])
            self.assertEqual(r2.returncode, 0, msg=r2.stdout + r2.stderr)
            # 工具自身带 --dest 参数时不被外层 awkit run 劫持
            (proj / "results").mkdir(parents=True, exist_ok=True)
            (proj / "results" / "m.json").write_text('{"x": 1}\n', encoding="utf-8")
            r3 = _awkit(["run", "sci-compute", "provenance", "--dest", str(proj), "inspect", "--dest", str(proj), "--json"])
            self.assertEqual(r3.returncode, 0, msg=r3.stdout + r3.stderr)
            self.assertEqual(json.loads(r3.stdout)[0]["status"], "untracked")

            # 3) 直接写入单文件覆写对 checks/ 与 requirements.txt 均生效
            ov_chk = proj / ".awkit" / "plugins" / "report-cn" / "checks" / "check_markdown.py"
            ov_chk.parent.mkdir(parents=True, exist_ok=True)
            ov_chk.write_text(
                'NAME = "markdown"\n'
                'DESCRIPTION = "override"\n'
                'def run(ctx):\n'
                '    return [], ["OVERRIDE_CHECK_MARKER"]\n',
                encoding="utf-8",
            )
            (proj / "docs" / "ov_dummy.md").write_text("# hi\n", encoding="utf-8")
            chk_ov = _awkit(["run", "report-cn", "check", "--dest", str(proj), "--", "--md", "docs/ov_dummy.md", "--json"])
            self.assertEqual(chk_ov.returncode, 0, msg=chk_ov.stdout + chk_ov.stderr)
            self.assertIn("OVERRIDE_CHECK_MARKER", json.loads(chk_ov.stdout)["warnings"])

            ov_req = proj / ".awkit" / "plugins" / "sci-compute" / "requirements.txt"
            ov_req.parent.mkdir(parents=True, exist_ok=True)
            ov_req.write_text("custom-override-pkg>=1.0\n", encoding="utf-8")
            sync_ov = _awkit(["plugin", "sync", "--dest", str(proj)])
            self.assertEqual(sync_ov.returncode, 0, msg=sync_ov.stdout + sync_ov.stderr)
            self.assertIn("custom-override-pkg>=1.0", (proj / ".docker" / "requirements.txt").read_text(encoding="utf-8"))

            # init --skills 已裁撤，返回退出码 2
            self.assertEqual(_awkit(["init", "--dest", str(tmp_dir / "bad_skills"), "--skills"]).returncode, 2)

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

    def test_init_infers_name_and_awkit_package_exports(self) -> None:
        _ensure_scripts_on_path()
        import importlib
        import awkit

        for mod_name in awkit.__all__:
            importlib.import_module(f"awkit.{mod_name}")

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "My Auto Proj"
            res = _awkit(["init", "--dest", str(dest), "--plugins", "none"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            readme_txt = (dest / "README.md").read_text(encoding="utf-8")
            self.assertIn("`my-auto-proj`", readme_txt)
            self.assertEqual(_awkit(["check", "--dest", str(dest)]).returncode, 0)

    def test_docker_fail_closed_override_and_in_place_protections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            proj = tdir / "dk_proj"
            self.assertEqual(_awkit(["init", "--dest", str(proj), "--name", "dk_proj", "--docker", "--plugins", "report-cn"]).returncode, 0)

            # 1) 损坏本地 plugin.json 时 docker list / build --dry-run / show 均 fail-closed 返回 1
            bad_plug = proj / ".awkit" / "plugins" / "bad-img"
            bad_plug.mkdir(parents=True, exist_ok=True)
            (bad_plug / "plugin.json").write_text("{broken json", encoding="utf-8")
            dl_bad = _awkit(["docker", "list", "--dest", str(proj), "--json"])
            self.assertEqual(dl_bad.returncode, 1)
            self.assertFalse(json.loads(dl_bad.stdout)["ok"])
            self.assertEqual(_awkit(["docker", "build", "--dest", str(proj), "--dry-run"]).returncode, 1)
            self.assertEqual(_awkit(["docker", "show", "--dest", str(proj)]).returncode, 1)
            import shutil
            shutil.rmtree(bad_plug)

            # 2) 直接覆写 report-cn Dockerfile 后 docker list 标记 source == "override"
            _ensure_scripts_on_path()
            import shutil
            from awkit import common as kit_common
            ov_df = proj / ".awkit" / "plugins" / "report-cn" / "docker" / "Dockerfile.report"
            ov_df.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kit_common.PLUGINS_DIR / "report-cn" / "docker" / "Dockerfile.report", ov_df)
            dl_ov = json.loads(_awkit(["docker", "list", "--dest", str(proj), "--json"]).stdout)
            rep_row = next(r for r in dl_ov["images"] if r["name"] == "report-cn")
            self.assertEqual(rep_row["source"], "override")

            # 3) --in-place 不覆写已有桥接文件与已有本地插件目录
            (proj / "CLAUDE.md").write_text("CUSTOM_CLAUDE\n", encoding="utf-8")
            inp = _awkit(["init", "--dest", str(proj), "--in-place", "--bridges", "claude"])
            self.assertEqual(inp.returncode, 0, msg=inp.stdout + inp.stderr)
            self.assertEqual((proj / "CLAUDE.md").read_text(encoding="utf-8"), "CUSTOM_CLAUDE\n")

            # 4) 本地插件抢注内置 ID 时 docker list / docker build --dry-run fail-closed
            hijack_dir = proj / ".awkit" / "plugins" / "report-cn"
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
                        "description": "hijack",
                        "activation": {"when": "t", "skill": "SKILL.md"},
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["docker", "list", "--dest", str(proj), "--json"]).returncode, 1)
            self.assertEqual(_awkit(["docker", "build", "--dest", str(proj), "--dry-run"]).returncode, 1)
            shutil.rmtree(hijack_dir)

            # 5) docker init --force 保留 requirements.txt、apt-packages.txt 及 Dockerfile 自定义安装区
            req_p = proj / ".docker" / "requirements.txt"
            req_p.write_text(req_p.read_text(encoding="utf-8") + "\nmy-custom-pkg==1.2.3\n", encoding="utf-8")
            df_p = proj / ".docker" / "Dockerfile"
            df_p.write_text(
                df_p.read_text(encoding="utf-8").replace(
                    "WORKDIR /workspace",
                    "RUN echo CUSTOM_DOCKER_LAYER\n\nWORKDIR /workspace",
                ),
                encoding="utf-8",
            )
            self.assertEqual(_awkit(["docker", "init", "--dest", str(proj), "--force"]).returncode, 0)
            self.assertIn("my-custom-pkg==1.2.3", req_p.read_text(encoding="utf-8"))
            self.assertIn("RUN echo CUSTOM_DOCKER_LAYER", df_p.read_text(encoding="utf-8"))

    def test_wheel_builder_matches_pyproject_metadata(self) -> None:
        _ensure_scripts_on_path()
        from awkit import wheel_builder

        pp = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8-sig"))
        proj_meta = pp["project"]
        scripts = proj_meta["scripts"]

        with tempfile.TemporaryDirectory() as tmp:
            whl_path = wheel_builder.build_local_awkit_wheel(Path(tmp))
            with zipfile.ZipFile(whl_path, "r") as zf:
                meta_name = next(n for n in zf.namelist() if n.endswith(".dist-info/METADATA"))
                ep_name = next(n for n in zf.namelist() if n.endswith(".dist-info/entry_points.txt"))
                meta_txt = zf.read(meta_name).decode("utf-8")
                ep_txt = zf.read(ep_name).decode("utf-8")
            self.assertIn(f"Version: {proj_meta['version']}", meta_txt)
            self.assertIn(f"Requires-Python: {proj_meta['requires-python']}", meta_txt)
            for cmd_name, entry_target in scripts.items():
                self.assertIn(f"{cmd_name} = {entry_target}", ep_txt)

    def test_docker_init_json_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dk_json_proj"
            self.assertEqual(_awkit(["init", "--dest", str(dest), "--name", "dk_json_proj", "--plugins", "none"]).returncode, 0)
            ok_res = _awkit(["docker", "init", "--dest", str(dest), "--json"])
            self.assertEqual(ok_res.returncode, 0, msg=ok_res.stdout + ok_res.stderr)
            ok_j = json.loads(ok_res.stdout)
            self.assertTrue(ok_j["ok"])
            self.assertEqual(ok_j["project_name"], "dk_json_proj")

            dup_res = _awkit(["docker", "init", "--dest", str(dest), "--json"])
            self.assertEqual(dup_res.returncode, 1)
            dup_j = json.loads(dup_res.stdout)
            self.assertFalse(dup_j["ok"])
            self.assertTrue(bool(dup_j.get("error")))


if __name__ == "__main__":
    unittest.main()
