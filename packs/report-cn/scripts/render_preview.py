#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 .docx / .pptx / .pdf 渲染为逐页 PNG 预览图，便于视觉核查排版。

用法（在 Docker 容器内执行）：
    python ai_src/docker_ctl.py exec -- python /workspace/ai_src/render_preview.py /workspace/deliverables/report.docx
    python ai_src/docker_ctl.py exec -- python /workspace/ai_src/render_preview.py /workspace/deliverables/slides.pptx --dpi 150
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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
    ap.add_argument("--outdir", type=Path, help="输出目录（默认 .ai-tmp/[<track>/]preview/<文件名>）")
    ap.add_argument("--track", default=os.environ.get("AI_TRACK", ""), help="可选：并行轨道名（默认读 AI_TRACK）")
    ap.add_argument("--dpi", type=int, default=150, help="渲染分辨率 DPI（默认 150）")
    args = ap.parse_args()

    src = args.input if args.input.is_absolute() else (ROOT / args.input)
    track = args.track.strip()
    default_dir = (ROOT / ".ai-tmp" / track / "preview" / src.stem) if track else (ROOT / ".ai-tmp" / "preview" / src.stem)
    out_dir = (
        (args.outdir if args.outdir.is_absolute() else (ROOT / args.outdir))
        if args.outdir
        else default_dir
    )
    render_to_pngs(src, out_dir, args.dpi)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
