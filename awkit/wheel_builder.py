#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯标准库本地 awkit Wheel 打包器（Level 2 支撑层，仅依赖 awkit.common）。"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import os
import zipfile
from pathlib import Path

from . import common


def build_local_awkit_wheel(dest_dir: Path) -> Path:
    """用纯标准库将当前宿主机 awkit（含 _bundled/template 与 _bundled/plugins）打包为本地 wheel。"""
    ver = common.parse_kit_version()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dist_name = "agent_workspace_kit"
    whl_path = dest_dir / f"{dist_name}-{ver}-py3-none-any.whl"
    dist_info = f"{dist_name}-{ver}.dist-info"

    pkg_dir = Path(__file__).resolve().parent
    records: list[tuple[str, str, int]] = []

    def _skip_rel(parts: tuple[str, ...]) -> bool:
        if "__pycache__" in parts:
            return True
        if parts and parts[-1].endswith((".pyc", ".pyo")):
            return True
        return False

    def _collect_tree(src_root: Path, arc_prefix: str, *, skip_top: set[str] | None = None) -> list[tuple[str, Path]]:
        items: list[tuple[str, Path]] = []
        if not src_root.is_dir():
            return items
        for fp in sorted(src_root.rglob("*"), key=lambda p: p.relative_to(src_root).as_posix()):
            if not fp.is_file():
                continue
            rel = fp.relative_to(src_root)
            if _skip_rel(rel.parts):
                continue
            if skip_top and rel.parts and rel.parts[0] in skip_top:
                continue
            if rel.parts[:2] == ("docker_base", "_awkit_dist") and fp.suffix.lower() == ".whl":
                continue
            if rel.parts[:3] == ("docker_base", "project_template", ".env"):
                continue
            items.append((f"{arc_prefix}/{rel.as_posix()}", fp))
        return items

    file_entries: list[tuple[str, Path]] = []
    file_entries.extend(_collect_tree(pkg_dir, "awkit", skip_top={"_bundled"}))
    file_entries.extend(_collect_tree(common.TEMPLATE_DIR, "awkit/_bundled/template"))
    file_entries.extend(_collect_tree(common.PLUGINS_DIR, "awkit/_bundled/plugins"))

    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def _write_bytes(arcname: str, data: bytes, *, executable: bool = False) -> None:
            zinfo = zipfile.ZipInfo(arcname)
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o100755 if executable else 0o100644
            zinfo.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(zinfo, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            records.append((arcname, f"sha256={digest}", len(data)))

        for arcname, src_fp in file_entries:
            is_exec = src_fp.suffix.lower() == ".sh" or (os.name != "nt" and os.access(src_fp, os.X_OK))
            _write_bytes(arcname, src_fp.read_bytes(), executable=is_exec)

        _write_bytes(
            f"{dist_info}/METADATA",
            (
                "Metadata-Version: 2.1\n"
                "Name: agent-workspace-kit\n"
                f"Version: {ver}\n"
                "Requires-Python: >=3.11\n"
            ).encode("utf-8"),
        )
        _write_bytes(
            f"{dist_info}/WHEEL",
            (
                "Wheel-Version: 1.0\n"
                "Generator: awkit\n"
                "Root-Is-Purelib: true\n"
                "Tag: py3-none-any\n"
            ).encode("utf-8"),
        )
        _write_bytes(
            f"{dist_info}/entry_points.txt",
            "[console_scripts]\nawkit = awkit.cli:main\nagent-workspace-kit = awkit.cli:main\n".encode("utf-8"),
        )

        rec_buf = io.StringIO(newline="")
        writer = csv.writer(rec_buf, lineterminator="\n")
        for arcname, sha_val, size in records:
            writer.writerow([arcname, sha_val, str(size)])
        writer.writerow([f"{dist_info}/RECORD", "", ""])
        zf.writestr(f"{dist_info}/RECORD", rec_buf.getvalue().encode("utf-8"))

    return whl_path
