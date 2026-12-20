#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（纯标准库，直接复用 awkit.plugin_runtime）。"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.parse
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from . import plugin_runtime

DIST_NAME = "agent-workspace-kit"


def _resolve_kit_roots(pkg_dir: Path | None = None) -> tuple[Path, Path, Path]:
    """解析模板根路径：优先源码仓库（含可编辑安装），否则回退已安装 wheel 内置 _bundled/。"""
    base = (pkg_dir or Path(__file__).resolve().parent).resolve()
    repo_candidate = base.parent
    if (repo_candidate / "template").is_dir() and (repo_candidate / "plugins").is_dir():
        return repo_candidate, repo_candidate / "template", repo_candidate / "plugins"
    bundled_root = base / "_bundled"
    if (bundled_root / "template").is_dir() and (bundled_root / "plugins").is_dir():
        return bundled_root, bundled_root / "template", bundled_root / "plugins"
    return repo_candidate, repo_candidate / "template", repo_candidate / "plugins"


REPO_ROOT, TEMPLATE_DIR, PLUGINS_DIR = _resolve_kit_roots()
DOCKER_BASE_DIR = Path(__file__).resolve().parent / "docker_base"

AWKIT_DIR_REL = ".awkit"
MANIFEST_REL = ".awkit/manifest.json"
CONFIG_REL = ".awkit/config.json"
PROJECT_PLUGINS_REL = ".awkit/plugins"
PROJECT_TASKS_REL = "docs/dev/tasks"
TMP_DIR_REL = ".awkit/tmp"
DECISIONS_REL = "docs/dev/decisions.md"
CHANGELOG_MD_REL = "docs/dev/changelog.md"
DEVCONTAINER_REL = ".devcontainer/devcontainer.json"

STANDARD_DIRS = (
    "src",
    "docs",
    "docs/dev",
    ".awkit/tmp",
)
GITKEEP_DIRS = ("src", "docs")

BASE_MANAGED_FILES: tuple[str, ...] = (
    ".docker/compose.yml",
    ".docker/Dockerfile.dockerignore",
    ".docker/README.md",
)

DOCKER_SEED_FILES: tuple[str, ...] = (
    ".docker/Dockerfile",
    ".docker/requirements.txt",
    ".docker/apt-packages.txt",
)


def managed_files_for_project(docker_enabled: bool = True) -> tuple[str, ...]:
    """返回指定运行模式下的受管文件清单（docker_enabled=False 时排除 .docker/*）。"""
    if docker_enabled:
        return BASE_MANAGED_FILES
    return tuple(p for p in BASE_MANAGED_FILES if not p.startswith(".docker/"))


BRIDGE_SPECS: dict[str, tuple[str, str]] = {
    "claude": (
        "CLAUDE.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "gemini": (
        "GEMINI.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "copilot": (
        ".github/copilot-instructions.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n请先完整阅读根目录 `AGENTS.md` 并严格遵守其中的全部规范。\n",
    ),
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
DIR_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
LEFTOVER_RE = re.compile(r"\{\{(?:PROJECT_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|KIT_VERSION)\}\}")
PART_B_RE = re.compile(r"(<!--\s*KIT:PART-B BEGIN[^>]*-->.*?<!--\s*KIT:PART-B END\s*-->)", re.DOTALL)
_SCP_REMOTE_RE = re.compile(
    r"^(?P<user>[^/@:\s]+)(?::(?P<password>[^/@\s]*))?@(?P<host>[A-Za-z0-9._-]+):(?P<path>[^\s]+)$"
)

COMPOSE_REL: str = plugin_runtime.COMPOSE_REL
DOCKER_ENV_REL: str = plugin_runtime.DOCKER_ENV_REL
DOCKER_ENV_AUTO_MARKER: str = plugin_runtime.DOCKER_ENV_AUTO_MARKER
DOCKER_ENV_TEMPLATE: str = plugin_runtime.DOCKER_ENV_TEMPLATE

detect_host_fonts_dir = plugin_runtime.detect_host_fonts_dir
detect_host_uid_gid = plugin_runtime.detect_host_uid_gid
parse_env_text = plugin_runtime.parse_env_text
read_docker_env = plugin_runtime.read_docker_env
render_docker_env_text = plugin_runtime.render_docker_env_text
write_docker_env = plugin_runtime.write_docker_env


def resolve_default_dest(explicit_dest: Path | None = None) -> Path:
    """解析默认目标项目根目录：显式传参取原路径，未传时从当前工作目录向上定位最近的 .awkit/ 根目录。"""
    if explicit_dest is not None:
        return Path(explicit_dest).resolve()
    cwd = Path.cwd().resolve()
    for cur in (cwd, *cwd.parents):
        if (cur / AWKIT_DIR_REL).is_dir():
            return cur
    return cwd


def is_in_container() -> bool:
    """判断当前是否运行在容器环境内。"""
    return os.environ.get("AWKIT_IN_CONTAINER") == "1" or Path("/.dockerenv").exists()


def configure_stdio() -> None:
    """强制标准输出/错误流使用 UTF-8，避免 Windows GBK 控制台输出 Unicode 符号崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def get_tz() -> timezone:
    return timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def parse_base_image(compose_path: Path | None = None) -> str:
    """从 template/.docker/compose.yml 的 BASE_IMAGE 读取默认基础镜像名，找不到时回退 common-ai-base:1。"""
    target = compose_path or (TEMPLATE_DIR / COMPOSE_REL)
    if not target.is_file():
        return "common-ai-base:1"
    return str(plugin_runtime.parse_default_base_image_from_compose(target.read_text(encoding="utf-8-sig")))


def parse_kit_version() -> str:
    """从唯一真源 pyproject.toml 读取当前模板语义化版本号；wheel 安装态回退已安装分发包元数据。"""
    pp_path = REPO_ROOT / "pyproject.toml"
    if pp_path.is_file():
        data = tomllib.loads(pp_path.read_text(encoding="utf-8-sig"))
        raw = str((data.get("project") or {}).get("version") or "").strip()
        if not raw or _parse_semver(raw) is None:
            raise RuntimeError(f"pyproject.toml 中 project.version 缺失或非合法语义化版本: {raw!r}")
        return raw
    try:
        raw = importlib.metadata.version(DIST_NAME).strip()
    except importlib.metadata.PackageNotFoundError as exc:
        raise RuntimeError(
            f"未找到版本号唯一真源 pyproject.toml ({pp_path}) 且未检测到已安装分发包 {DIST_NAME!r}"
        ) from exc
    if not raw or _parse_semver(raw) is None:
        raise RuntimeError(f"已安装分发包 {DIST_NAME!r} 的版本号非合法语义化版本: {raw!r}")
    return raw


def check_cli_version_against_project(dest: Path) -> str | None:
    """比对当前 awkit 版本与项目 .awkit/manifest.json 的 kit_version；若 CLI 更旧则返回告警。"""
    mp = resolve_manifest_path(dest)
    if mp is None:
        return None
    try:
        data = json.loads(mp.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    proj_ver = str(data.get("kit_version") or "").strip()
    proj_sv = _parse_semver(proj_ver)
    if proj_sv is None:
        return None
    try:
        cli_ver = parse_kit_version()
        cli_sv = _parse_semver(cli_ver)
    except Exception:
        return None
    if cli_sv is not None and cli_sv < proj_sv:
        return (
            f"[WARN] 当前 awkit 版本 (v{cli_ver}) 低于项目基线 (v{proj_ver})，"
            "请升级当前环境中的 awkit（或在宿主机重建容器镜像以同步 /opt/awkit）。"
        )
    return None


def read_project_config(dest: Path) -> dict[str, Any]:
    """读取项目 .awkit/config.json（缺失时返回空字典）。"""
    cfg_path = dest / CONFIG_REL
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def read_plugin_config(dest: Path, plugin_id: str) -> dict[str, Any]:
    """读取项目 .awkit/config.json 中 plugins.<plugin_id> 的项目级默认配置。"""
    cfg = read_project_config(dest)
    plugins_cfg = cfg.get("plugins")
    if isinstance(plugins_cfg, dict):
        pcfg = plugins_cfg.get(plugin_id)
        if isinstance(pcfg, dict):
            return dict(pcfg)
    return {}


def write_project_config(dest: Path, cfg: dict[str, Any]) -> Path:
    cfg_path = dest / CONFIG_REL
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return cfg_path


def _read_direct_url_info() -> dict:
    try:
        raw = importlib.metadata.distribution(DIST_NAME).read_text("direct_url.json")
    except Exception:
        return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def get_kit_commit() -> str:
    if (REPO_ROOT / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            res = None
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    vcs_info = _read_direct_url_info().get("vcs_info")
    if isinstance(vcs_info, dict):
        commit_id = str(vcs_info.get("commit_id") or "").strip()
        if re.match(r"^[0-9a-fA-F]{7,40}$", commit_id):
            return commit_id[:7].lower()
    return "unknown"


def sanitize_git_remote(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urllib.parse.urlsplit(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https", "ssh", "git"):
            return ""
        host = parsed.hostname
        if not host:
            return ""
        hostport = f"[{host}]" if ":" in host else host
        try:
            port = parsed.port
        except ValueError:
            return ""
        if port is not None:
            hostport = f"{hostport}:{port}"
        return urllib.parse.urlunsplit((scheme, hostport, parsed.path, "", ""))

    m_scp = _SCP_REMOTE_RE.match(raw)
    if m_scp:
        host = m_scp.group("host")
        path = m_scp.group("path")
        if len(host) <= 1 or "\\" in path:
            return ""
        if m_scp.group("password") is not None:
            return f"{host}:{path}"
        return f"{m_scp.group('user')}@{host}:{path}"

    return ""


def get_kit_source(repo_root: Path | None = None) -> str:
    root = repo_root or REPO_ROOT
    if (root / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "-C", str(root), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            res = None
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return sanitize_git_remote(res.stdout.strip())
    if repo_root is None:
        raw_url = _read_direct_url_info().get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            return sanitize_git_remote(raw_url)
    return ""


def normalize_compose_for_hash(text: str) -> str:
    return str(plugin_runtime.normalize_compose_for_hash(text))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    try:
        return sha256_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_managed_file(path: Path, rel: str) -> str:
    if rel == COMPOSE_REL:
        return sha256_text(normalize_compose_for_hash(path.read_text(encoding="utf-8-sig")))
    return sha256_file(path)


def extract_part_b(agents_text: str) -> tuple[str, int, int] | None:
    m = PART_B_RE.search(agents_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


def find_sec0_end(agents_text: str) -> int:
    """定位 `0. 阅读须知` 的结束偏移（新结构下 `# Part A` 之前）。"""
    candidates: list[int] = []
    m = PART_B_RE.search(agents_text)
    if m:
        candidates.append(m.start(1))
    m_pa = re.search(r"^# Part A\b", agents_text, re.MULTILINE)
    if m_pa:
        candidates.append(m_pa.start())
    m_pb = re.search(r"^# Part B\b", agents_text, re.MULTILINE)
    if m_pb:
        candidates.append(m_pb.start())
    return min(candidates) if candidates else len(agents_text)


def extract_sec0_normalized(agents_text: str) -> str:
    head = agents_text[: find_sec0_end(agents_text)]
    head = re.sub(r"^> \*\*模板基线\*\*.*$", "> **模板基线**", head, count=1, flags=re.MULTILINE)
    return head.replace("\r\n", "\n").strip()


def splice_agents_managed(
    cur_agents: str,
    new_agents: str,
    new_pb: tuple[str, int, int],
    cur_pb: tuple[str, int, int],
) -> str:
    """在保留用户 Part A 的前提下，更新 AGENTS.md 的 `0. 阅读须知` 与受管 `Part B`（KIT:PART-B）。"""
    new_sec0_end = find_sec0_end(new_agents)
    cur_sec0_end = find_sec0_end(cur_agents)
    return new_agents[:new_sec0_end] + cur_agents[cur_sec0_end : cur_pb[1]] + new_pb[0] + cur_agents[cur_pb[2] :]


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", ver.strip().lstrip("v"))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


parse_semver = _parse_semver


def parse_bridges(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    tokens = [x.strip().lower() for x in raw.split(",") if x.strip()]
    if "all" in tokens:
        return list(BRIDGE_SPECS.keys())
    unknown = [t for t in tokens if t not in BRIDGE_SPECS]
    if unknown:
        raise ValueError(f"未知工具桥接选项 {unknown}（可选: all 或 {list(BRIDGE_SPECS)}）")
    return list(dict.fromkeys(tokens))


def write_bridge_files(dest: Path, bridges: list[str]) -> list[str]:
    written: list[str] = []
    for key in bridges:
        rel, content = BRIDGE_SPECS[key]
        fp = dest / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8", newline="\n")
        written.append(rel)
    return written


def build_devcontainer_json(project_title: str) -> str:
    payload = {
        "name": project_title,
        "dockerComposeFile": ["../.docker/compose.yml"],
        "service": "box",
        "workspaceFolder": "/workspace",
        "overrideCommand": False,
        "shutdownAction": "none",
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_devcontainer_file(dest: Path, project_title: str) -> Path:
    fp = dest / DEVCONTAINER_REL
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(build_devcontainer_json(project_title), encoding="utf-8", newline="\n")
    return fp


def append_lines(path: Path, lines: list[str]) -> list[str]:
    if not lines:
        return []
    old = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    existing_set = {l.strip() for l in old.splitlines() if l.strip()}
    to_add = [l for l in lines if not l.strip() or l.strip() not in existing_set]
    if not any(l.strip() for l in to_add):
        return []
    sep = "\n" if old and not old.endswith("\n") else ""
    extra = ("\n" if old.strip() else "") + "\n".join(to_add) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(old + sep + extra, encoding="utf-8", newline="\n")
    return to_add


def build_plugins_manifest_map(
    dest: Path,
    active_plugins: dict[str, tuple[Path, dict[str, Any], str]] | None = None,
    *,
    builtin_plugins_dir: Path | None = None,
) -> dict[str, dict[str, str]]:
    """构造清单 schema v3 的 plugins.<id> = {version, source, digest} 摘要映射。"""
    active = (
        active_plugins
        if active_plugins is not None
        else plugin_runtime.discover_active_plugins(dest, builtin_plugins_dir or PLUGINS_DIR)[0]
    )
    out: dict[str, dict[str, str]] = {}
    for pid, (pdir, pdata, src_kind) in sorted(active.items()):
        entry_meta: dict[str, str] = {
            "version": str(pdata.get("version", "")),
            "source": str(src_kind),
            "digest": plugin_runtime.sha256_dir(pdir),
        }
        if src_kind == "builtin":
            ov_dir = dest / PROJECT_PLUGINS_REL / pid
            if ov_dir.is_dir() and not (ov_dir / "plugin.json").is_file():
                has_ov_file = any(
                    fp.is_file() and "__pycache__" not in fp.parts and fp.suffix.lower() not in (".pyc", ".pyo")
                    for fp in ov_dir.rglob("*")
                )
                if has_ov_file:
                    entry_meta["override_digest"] = plugin_runtime.sha256_dir(ov_dir)
        out[pid] = entry_meta
    return out


def build_manifest(
    dest: Path,
    kit_version: str,
    kit_commit: str,
    project_name: str,
    project_title: str,
    project_desc: str,
    base_image: str,
    enabled_plugins: list[str] | None = None,
    bridges: list[str] | None = None,
    part_b_override: str | None = None,
    resolved_conflicts: dict[str, dict] | None = None,
    devcontainer: bool = False,
    applied_migrations: list[str] | None = None,
    kit_source: str | None = None,
    docker: bool = True,
    plugins_meta: dict[str, dict[str, str]] | None = None,
) -> dict:
    agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8-sig")
    pb = extract_part_b(agents_txt)
    part_b_hash = sha256_text(pb[0]) if pb else ""
    sec0_hash = sha256_text(extract_sec0_normalized(agents_txt))

    docker_enabled = bool(docker)
    managed_hashes: dict[str, str] = {}
    for rel in managed_files_for_project(docker_enabled):
        fp = dest / rel
        if fp.is_file():
            managed_hashes[rel] = sha256_managed_file(fp, rel)

    eff_plugins_meta = plugins_meta if plugins_meta is not None else build_plugins_manifest_map(dest)
    if enabled_plugins is None:
        eff_enabled = sorted(eff_plugins_meta.keys())
    else:
        eff_enabled = sorted(set(enabled_plugins) | set(eff_plugins_meta.keys()))

    manifest: dict = {
        "schema_version": 3,
        "kit_version": kit_version,
        "kit_commit": kit_commit,
    }
    clean_source = sanitize_git_remote(kit_source or "")
    if clean_source:
        manifest["kit_source"] = clean_source

    manifest.update(
        {
            "docker": docker_enabled,
            "project": {
                "name": project_name,
                "title": project_title,
                "desc": project_desc,
                "base_image": base_image if docker_enabled else "",
            },
            "enabled_plugins": eff_enabled,
            "plugins": eff_plugins_meta,
            "bridges": list(bridges or []),
            "devcontainer": bool(devcontainer),
            "applied_migrations": list(dict.fromkeys(applied_migrations or [])),
            "part_b": {
                "sha256": part_b_hash,
                "sec0_sha256": sec0_hash,
                "override": part_b_override,
            },
            "managed": managed_hashes,
            "upgrade_status": "complete",
            "pending_conflicts": [],
            "resolved_conflicts": dict(resolved_conflicts or {}),
        }
    )
    return manifest


def resolve_manifest_path(dest: Path) -> Path | None:
    cur = dest / MANIFEST_REL
    return cur if cur.is_file() else None


def write_manifest(dest: Path, manifest: dict) -> Path:
    mp = dest / MANIFEST_REL
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return mp
