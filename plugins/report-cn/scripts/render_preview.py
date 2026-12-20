#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 .docx / .pptx / .pdf 渲染为逐页 PNG 预览图，便于视觉核查排版。

用法（在 box 容器内执行）：
    docker compose -f .docker/compose.yml exec box awkit run report-cn render_preview -- docs/report.docx
    docker compose -f .docker/compose.yml exec box awkit run report-cn render_preview -- docs/slides.pptx --dpi 150 --pages 1-3,8
"""
from __future__ import annotations

import argparse
import json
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


def parse_page_ranges(spec: str | None) -> list[tuple[int, int]]:
    """解析页码范围字符串（如 '1-3,5,8-10'）为 [(start, end), ...]。"""
    if not spec or not spec.strip():
        return []
    ranges: list[tuple[int, int]] = []
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            bits = part.split("-")
            if len(bits) != 2 or not bits[0].strip().isdigit() or not bits[1].strip().isdigit():
                raise ValueError(f"非法页码范围片段: {part!r}（示例: 1-3,5,8-10）")
            start, end = int(bits[0].strip()), int(bits[1].strip())
            if start < 1 or end < start:
                raise ValueError(f"页码范围须满足 1 <= start <= end: {part!r}")
            ranges.append((start, end))
        else:
            if not part.isdigit():
                raise ValueError(f"非法页码: {part!r}（示例: 1-3,5,8-10）")
            num = int(part)
            if num < 1:
                raise ValueError(f"页码必须 >= 1: {part!r}")
            ranges.append((num, num))
    if not ranges:
        raise ValueError(f"未解析到有效页码: {spec!r}")
    return ranges


def _run_pdftoppm(pdf_path: Path, prefix: Path, dpi: int, page_ranges: list[tuple[int, int]]) -> None:
    if not page_ranges:
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
            check=True,
        )
        return
    for start, end in page_ranges:
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), "-f", str(start), "-l", str(end), str(pdf_path), str(prefix)],
            check=True,
        )


def render_to_pngs(
    src: Path,
    out_dir: Path,
    dpi: int,
    *,
    pages: str | None = None,
    quiet: bool = False,
) -> list[Path]:
    if not src.is_file():
        raise FileNotFoundError(f"输入文件不存在: {src}")
    page_ranges = parse_page_ranges(pages)

    out_dir.mkdir(parents=True, exist_ok=True)
    for old_png in out_dir.glob("page-*.png"):
        old_png.unlink(missing_ok=True)

    ext = src.suffix.lower()
    prefix = out_dir / "page"
    if ext == ".pdf":
        _run_pdftoppm(src, prefix, dpi, page_ranges)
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
            _run_pdftoppm(pdf_path, prefix, dpi, page_ranges)
    else:
        raise ValueError(f"不支持的文件格式: {ext}")

    pngs = sorted(out_dir.glob("page-*.png"))
    if not quiet:
        pages_hint = f" (pages={pages})" if pages else ""
        print(f"[PREVIEW] {src.name}{pages_hint} -> {len(pngs)} 页 PNG 已输出至 {out_dir}")
    return pngs


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _load_plugin_config() -> dict[str, object]:
    raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input", type=Path, help="待渲染的 .docx / .pptx / .pdf 文件路径")
    ap.add_argument("-o", "--outdir", type=Path, help="输出目录（默认 .awkit/tmp/preview/<文件名>）")
    ap.add_argument("--dpi", type=int, default=None, help="渲染分辨率 DPI（默认 150）")
    ap.add_argument("--pages", default=None, help="可选页码范围（如 1-3,8；默认渲染全部页面）")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = ap.parse_args(argv)

    pcfg = _load_plugin_config()
    eff_dpi = args.dpi
    if eff_dpi is None:
        cfg_dpi = pcfg.get("dpi")
        eff_dpi = cfg_dpi if isinstance(cfg_dpi, int) and not isinstance(cfg_dpi, bool) and cfg_dpi > 0 else 150
    eff_pages = args.pages
    if eff_pages is None:
        cfg_pages = pcfg.get("preview_pages") if pcfg.get("preview_pages") is not None else pcfg.get("pages")
        if isinstance(cfg_pages, str) and cfg_pages.strip():
            eff_pages = cfg_pages.strip()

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
    try:
        pngs = render_to_pngs(src, out_dir, eff_dpi, pages=eff_pages, quiet=args.json)
    except (FileNotFoundError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "input": str(src),
                    "outdir": str(out_dir),
                    "dpi": eff_dpi,
                    "pages": eff_pages,
                    "count": len(pngs),
                    "files": [str(p) for p in pngs],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
