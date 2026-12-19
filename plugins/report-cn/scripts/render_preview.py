#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 .docx / .pptx / .pdf 渲染为逐页 PNG 预览图，便于视觉核查排版。

用法（在 box 容器内执行）：
    docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/render_preview.py deliverables/report.docx
    docker compose -f .docker/compose.yml exec box python ai_plugins/report-cn/scripts/render_preview.py deliverables/slides.pptx --dpi 150
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path


_ROOT_MARKERS = (".awkit", ".docker", "docs")


def _is_project_root(cand: Path) -> bool:
    return (cand / "AGENTS.md").is_file() and any((cand / m).is_dir() for m in _ROOT_MARKERS)


def _resolve_project_root(hint_path: Path | None = None) -> Path:
    fallback_agents: Path | None = None
    if hint_path is not None:
        resolved_hint = hint_path.resolve()
        cur = resolved_hint if resolved_hint.is_dir() else resolved_hint.parent
        for cand in (cur, *cur.parents):
            if _is_project_root(cand):
                return cand
            if (cand / "AGENTS.md").is_file() and fallback_agents is None:
                fallback_agents = cand
    env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
    if env_root and Path(env_root).is_dir():
        return Path(env_root).resolve()
    resolved = Path(__file__).resolve()
    if len(resolved.parents) >= 5 and resolved.parents[2].name == "plugins" and resolved.parents[3].name == ".awkit":
        cand = resolved.parents[4]
        if (cand / "AGENTS.md").is_file() or (cand / ".awkit").is_dir():
            return cand
    cwd = Path.cwd().resolve()
    for cand in (cwd, *cwd.parents):
        if _is_project_root(cand):
            return cand
        if (cand / "AGENTS.md").is_file() and fallback_agents is None:
            fallback_agents = cand
    if fallback_agents is not None:
        return fallback_agents
    return cwd


ROOT = _resolve_project_root()


def render_to_pngs(src: Path, out_dir: Path, dpi: int) -> list[Path]:
    if not src.is_file():
        raise FileNotFoundError(f"输入文件不存在: {src}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for old_png in out_dir.glob("page-*.png"):
        old_png.unlink(missing_ok=True)

    ext = src.suffix.lower()
    prefix = out_dir / "page"
    if ext == ".pdf":
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), str(src), str(prefix)],
            check=True,
        )
    elif ext in (".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls"):
        with (
            tempfile.TemporaryDirectory(prefix="lo_profile_") as lo_profile,
            tempfile.TemporaryDirectory(prefix="lo_pdf_") as lo_pdf_dir,
        ):
            profile_uri = Path(lo_profile).resolve().as_uri()
            cmd = [
                "libreoffice",
                "--headless",
                f"-env:UserInstallation={profile_uri}",
                "--convert-to",
                "pdf",
                "--outdir",
                lo_pdf_dir,
                str(src),
            ]
            subprocess.run(cmd, check=True)
            pdf_path = Path(lo_pdf_dir) / f"{src.stem}.pdf"
            if not pdf_path.is_file():
                raise RuntimeError(f"LibreOffice 未生成预期 PDF: {pdf_path}")
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
                check=True,
            )
    else:
        raise ValueError(f"不支持的文件格式: {ext}")

    pngs = sorted(out_dir.glob("page-*.png"))
    print(f"[PREVIEW] {src.name} -> {len(pngs)} 页 PNG 已输出至 {out_dir}")
    return pngs


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path, help="待渲染的 .docx / .pptx / .pdf 文件路径")
    ap.add_argument("--outdir", type=Path, help="输出目录（默认 .awkit/tmp/preview/<文件名>）")
    ap.add_argument("--dpi", type=int, default=150, help="渲染分辨率 DPI（默认 150）")
    args = ap.parse_args()

    if args.input.is_absolute():
        src = args.input
        root = _resolve_project_root(src)
    else:
        root = _resolve_project_root()
        src = root / args.input
        if not src.is_file() and (Path.cwd() / args.input).is_file():
            src = (Path.cwd() / args.input).resolve()
            root = _resolve_project_root(src)

    default_dir = root / ".awkit" / "tmp" / "preview" / src.stem
    out_dir = (
        (args.outdir if args.outdir.is_absolute() else (root / args.outdir))
        if args.outdir
        else default_dir
    )
    render_to_pngs(src, out_dir, args.dpi)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
