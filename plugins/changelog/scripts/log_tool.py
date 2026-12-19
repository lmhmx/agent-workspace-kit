#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""结构化分级标签日志工具（跨项目通用版，纯标准库零依赖）。

用法示例（在宿主机项目根目录执行）：
    awkit run changelog log_tool -- tags
    awkit run changelog log_tool -- add --tool <工具名> -l C -a refine -t docs -m "摘要"
    awkit run changelog log_tool -- list -l M
    awkit run changelog log_tool -- list -t env
    awkit run changelog log_tool -- render
    awkit run changelog log_tool -- validate
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _default_root() -> Path:
    env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
    if env_root:
        cand = Path(env_root)
        if cand.is_dir():
            return cand.resolve()
    script_path = Path(__file__).resolve()
    script_dir = script_path.parent
    # .awkit/plugins/<id>/scripts/log_tool.py -> 向上 4 级到项目根
    if (
        len(script_path.parents) >= 5
        and script_dir.name == "scripts"
        and script_path.parents[2].name == "plugins"
        and script_path.parents[3].name == ".awkit"
    ):
        return script_path.parents[4]
    cwd = Path.cwd().resolve()
    for cur in (cwd, *cwd.parents):
        if (cur / ".awkit").is_dir() or (cur / "AGENTS.md").is_file():
            return cur
    return cwd


ROOT = _default_root()

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$")
TRACK_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}$")
BJ_TZ = timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _lock_dir(root: Path) -> Path:
    return root / ".awkit" / "tmp"


@contextlib.contextmanager
def _file_lock(root: Path, timeout: float = 5.0):
    lock_dir = _lock_dir(root)
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / ".log.lock"
    deadline = time.monotonic() + timeout
    token = f"{os.getpid()}:{time.time_ns()}"
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, token.encode("utf-8"))
            finally:
                os.close(fd)
            break
        except FileExistsError:
            recovered = False
            try:
                if time.time() - lock_path.stat().st_mtime > 60.0:
                    stale_path = lock_dir / f".log.lock.stale.{os.getpid()}.{time.time_ns()}"
                    try:
                        os.replace(str(lock_path), str(stale_path))
                        recovered = True
                    except OSError:
                        pass
                    if recovered:
                        try:
                            stale_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError(f"等待日志写入锁超时: {lock_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            if lock_path.is_file() and lock_path.read_text(encoding="utf-8", errors="ignore").strip() == token:
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _paths(root: Path) -> tuple[Path, Path, Path]:
    awkit_dir = root / ".awkit"
    return awkit_dir / "log_schema.json", awkit_dir / "events.jsonl", root / "docs" / "dev" / "changelog.md"


def load_schema(root: Path = ROOT) -> dict:
    schema_path, _, _ = _paths(root)
    if not schema_path.is_file():
        raise FileNotFoundError(f"未找到日志词表: {schema_path}")
    return json.loads(schema_path.read_text(encoding="utf-8-sig"))


def validate_event(ev: dict, schema: dict, line_no: int | None = None) -> list[str]:
    prefix = f"L{line_no}: " if line_no is not None else ""
    errs: list[str] = []
    if not isinstance(ev, dict):
        return [f"{prefix}事件必须为 JSON 对象"]

    limits = schema.get("limits", {})
    max_tags = int(limits.get("max_tags_per_event", 2))
    max_len = int(limits.get("max_summary_len", 100))
    levels = schema.get("levels", {})
    actions = schema.get("actions", {})
    allowed_tags = schema.get("tags", {})

    ts = ev.get("ts")
    if not isinstance(ts, str) or not TS_RE.match(ts):
        errs.append(f"{prefix}ts 格式非法（需 YYYY-MM-DD 或 YYYY-MM-DD HH:MM）: {ts!r}")

    level = ev.get("level")
    if not isinstance(level, str) or level not in levels:
        errs.append(f"{prefix}非法 level={level!r}（允许: {list(levels)}）")

    action = ev.get("action")
    if not isinstance(action, str) or action not in actions:
        errs.append(f"{prefix}非法 action={action!r}（允许: {list(actions)}）")

    tags = ev.get("tags")
    if not isinstance(tags, list) or not tags:
        errs.append(f"{prefix}tags 必须为非空字符串列表")
    else:
        if len(tags) > max_tags:
            errs.append(f"{prefix}tags 数量超限 ({len(tags)} > {max_tags}): {tags}")
        if any(not isinstance(t, str) for t in tags):
            errs.append(f"{prefix}tags 元素必须为字符串: {tags}")
        else:
            if len(set(tags)) != len(tags):
                errs.append(f"{prefix}tags 存在重复项: {tags}")
            bad = [t for t in tags if t not in allowed_tags]
            if bad:
                errs.append(f"{prefix}存在未注册 tag: {bad}（允许: {list(allowed_tags)}）")

    tool = ev.get("tool")
    if not isinstance(tool, str) or not tool.strip():
        errs.append(f"{prefix}tool 必须为非空字符串")

    summary = ev.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        errs.append(f"{prefix}summary 必须为非空字符串")
    else:
        if "\n" in summary or "\r" in summary:
            errs.append(f"{prefix}summary 不得包含换行符（\\r / \\n）")
        if len(summary) > max_len:
            errs.append(f"{prefix}summary 超长 ({len(summary)} > {max_len})")

    if "refs" in ev:
        refs = ev["refs"]
        if not isinstance(refs, list) or any(not isinstance(r, str) or not r.strip() for r in refs):
            errs.append(f"{prefix}refs 若提供则须为非空字符串列表")

    if "track" in ev:
        track = ev["track"]
        if not isinstance(track, str) or not TRACK_RE.match(track):
            errs.append(f"{prefix}track 非法（仅允许 1-40 位字母/数字/_/./-）: {track!r}")

    return errs


def load_events_with_lines(root: Path = ROOT) -> tuple[list[tuple[int, dict]], list[str]]:
    _, events_path, _ = _paths(root)
    if not events_path.is_file():
        return [], [f"未找到事件底账: {events_path}"]
    events: list[tuple[int, dict]] = []
    errors: list[str] = []
    for idx, raw in enumerate(events_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"L{idx}: JSON 解析失败: {exc}")
            continue
        events.append((idx, obj))
    return events, errors


def load_events(root: Path = ROOT) -> tuple[list[dict], list[str]]:
    pairs, errors = load_events_with_lines(root)
    return [ev for _, ev in pairs], errors


def _format_event_line(ev: dict) -> str:
    tag_str = "".join(f"[#{t}]" for t in ev["tags"])
    track_str = f"[@{ev['track']}]" if ev.get("track") else ""
    warn = "⚠️ " if ev["action"] == "breaking" else ""
    refs = ev.get("refs")
    ref_suffix = f"（refs: {', '.join(refs)}）" if refs else ""
    return f"- {warn}[{ev['level']}]{tag_str}{track_str}[{ev['action']}] {ev['ts']} · {ev['tool']} · {ev['summary']}{ref_suffix}"


def render_markdown(events: list[dict], schema: dict) -> str:
    recent_n = int(schema.get("limits", {}).get("recent_changes_in_view", 15))
    milestones = sorted(
        (ev for ev in events if ev["level"] == "M" or ev["action"] == "breaking"),
        key=lambda e: e["ts"],
    )
    changes = [
        ev
        for _, ev in sorted(
            (
                (idx, ev)
                for idx, ev in enumerate(events)
                if ev["level"] == "C" and ev["action"] != "breaking"
            ),
            key=lambda item: (item[1]["ts"], item[0]),
            reverse=True,
        )[:recent_n]
    ]

    level_keys = list(schema.get("levels", {"M": "", "C": ""}).keys())
    counts = {lv: sum(1 for e in events if e.get("level") == lv) for lv in level_keys}
    count_str = ", ".join(f"{lv}={counts[lv]}" for lv in level_keys)

    lines = [
        "<!-- AUTO-GENERATED by awkit run changelog log_tool render; DO NOT EDIT MANUALLY -->",
        "# 变更日志（自动视图）",
        "",
        "> **底账与词表**：全量事件存于 [`events.jsonl`](../../.awkit/events.jsonl)，受控分级与标签定义见 [`log_schema.json`](../../.awkit/log_schema.json)。",
        "> **常用命令**：新增 `awkit run changelog log_tool -- add --tool <工具名> -l <M|C> -a <action> -t <tag1,tag2> -m \"<摘要>\"`；检索 `list --tag <tag>`。",
        "",
        "## 破坏性变更与里程碑（[M] / ⚠️ breaking）",
        "",
    ]
    if milestones:
        lines.extend(_format_event_line(ev) for ev in milestones)
    else:
        lines.append("- （暂无里程碑记录）")

    lines.extend([
        "",
        f"## 近期常规变更（[C]，最近 {recent_n} 条）",
        "",
    ])
    if changes:
        lines.extend(_format_event_line(ev) for ev in changes)
    else:
        lines.append("- （暂无活跃 C 级变更）")

    t_hint = (
        "；T 级事务仅存底账，用 `awkit run changelog log_tool -- list -l T` 查阅。"
        if "T" in counts
        else "。"
    )
    lines.extend([
        "",
        f"> 统计：总计 {len(events)} 条（{count_str}）{t_hint}",
        "",
    ])
    return "\n".join(lines)


def validate_all(root: Path = ROOT) -> tuple[list[str], dict]:
    issues: list[str] = []
    try:
        schema = load_schema(root)
    except Exception as exc:
        return [str(exc)], {"total": 0, "M": 0, "C": 0}

    indexed_events, parse_errs = load_events_with_lines(root)
    issues.extend(parse_errs)
    events = [ev for _, ev in indexed_events]
    for line_no, ev in indexed_events:
        issues.extend(validate_event(ev, schema, line_no=line_no))

    level_keys = list(schema.get("levels", {"M": "", "C": ""}).keys())
    stats = {"total": len(events)}
    for lv in level_keys:
        stats[lv] = sum(1 for e in events if isinstance(e, dict) and e.get("level") == lv)

    _, _, changelog_path = _paths(root)
    if not issues:
        expected = render_markdown(events, schema).replace("\r\n", "\n")
        if not changelog_path.is_file():
            issues.append(f"缺少自动视图文件: {changelog_path}")
        else:
            actual = changelog_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
            if actual != expected:
                issues.append("docs/dev/changelog.md 与 .awkit/events.jsonl 不同步，请运行 awkit run changelog log_tool render")

    return issues, stats


def _resolve_root(args: argparse.Namespace) -> Path:
    return (args.root if args.root is not None else ROOT).resolve()


def _cmd_tags(args: argparse.Namespace) -> int:
    root = _resolve_root(args)
    schema = load_schema(root)
    print("=== 影响度级别 (levels) ===")
    for k, v in schema["levels"].items():
        print(f"  {k}: {v}")
    print("=== 动作类型 (actions) ===")
    for k, v in schema["actions"].items():
        print(f"  {k}: {v}")
    print("=== 受控领域标签 (tags) ===")
    for k, v in schema["tags"].items():
        print(f"  {k}: {v}")
    print(f"=== 约束 (limits) ===\n  {schema['limits']}")
    return 0


def _cmd_add(args: argparse.Namespace) -> int:
    if not args.tool.strip():
        print(
            "[FAIL] 必须通过 --tool <工具名>（或环境变量 AI_TOOL_NAME）显式指定执行工具（如 Human / Antigravity / ClaudeCode / Codex）",
            file=sys.stderr,
        )
        return 1
    root = _resolve_root(args)
    _, events_path, changelog_path = _paths(root)
    schema = load_schema(root)
    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    ts = args.ts or datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M")
    ev: dict = {
        "ts": ts,
        "level": args.level,
        "action": args.action,
        "tags": tags,
        "tool": args.tool.strip(),
        "summary": args.summary.strip(),
    }
    if args.refs:
        refs = [r.strip() for r in args.refs.split(",") if r.strip()]
        if refs:
            ev["refs"] = refs
    if args.track:
        ev["track"] = args.track.strip()

    errs = validate_event(ev, schema)
    if errs:
        print("[FAIL] 事件校验失败：", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        print(f"合法 levels: {list(schema['levels'])}", file=sys.stderr)
        print(f"合法 actions: {list(schema['actions'])}", file=sys.stderr)
        print(f"合法 tags: {list(schema['tags'])}", file=sys.stderr)
        return 1

    with _file_lock(root):
        events_path.parent.mkdir(parents=True, exist_ok=True)
        needs_leading_nl = False
        if events_path.is_file() and events_path.stat().st_size > 0:
            with events_path.open("rb") as rfh:
                rfh.seek(-1, os.SEEK_END)
                needs_leading_nl = rfh.read(1) != b"\n"
        with events_path.open("a", encoding="utf-8", newline="\n") as fh:
            prefix = "\n" if needs_leading_nl else ""
            fh.write(prefix + json.dumps(ev, ensure_ascii=False) + "\n")

        should_render = not args.no_render
        rendered_ok = False
        render_warn = ""
        if should_render:
            indexed_events, parse_errs = load_events_with_lines(root)
            val_errs = list(parse_errs)
            for line_no, item in indexed_events:
                val_errs.extend(validate_event(item, schema, line_no=line_no))
            if val_errs:
                render_warn = f"[WARN] events.jsonl 存在历史格式问题，已跳过自动渲染 changelog.md: {val_errs[0]}"
            else:
                events = [item for _, item in indexed_events]
                changelog_path.parent.mkdir(parents=True, exist_ok=True)
                changelog_path.write_text(render_markdown(events, schema), encoding="utf-8", newline="\n")
                rendered_ok = True

        print(f"[OK] 已写入 events.jsonl: {_format_event_line(ev)}")
        if rendered_ok:
            print(f"[OK] 已刷新 {changelog_path.relative_to(root)}")
        elif render_warn:
            print(render_warn, file=sys.stderr)
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    root = _resolve_root(args)
    _, _, changelog_path = _paths(root)
    schema = load_schema(root)
    with _file_lock(root):
        indexed_events, parse_errs = load_events_with_lines(root)
        if parse_errs:
            for e in parse_errs:
                print(f"[FAIL] {e}", file=sys.stderr)
            return 1
        errs: list[str] = []
        for line_no, ev in indexed_events:
            errs.extend(validate_event(ev, schema, line_no=line_no))
        if errs:
            for e in errs:
                print(f"[FAIL] {e}", file=sys.stderr)
            return 1
        events = [ev for _, ev in indexed_events]
        changelog_path.parent.mkdir(parents=True, exist_ok=True)
        changelog_path.write_text(render_markdown(events, schema), encoding="utf-8", newline="\n")
        print(f"[OK] 已渲染 {changelog_path.relative_to(root)}（共 {len(events)} 条事件）")
    return 0


def _check_list_event_shape(ev: object) -> str | None:
    if not isinstance(ev, dict):
        return "事件必须为 JSON 对象"
    for key in ("ts", "level", "action", "tool", "summary"):
        if key not in ev or not isinstance(ev[key], str):
            return f"缺少必需字符串字段 {key}"
    tags = ev.get("tags")
    if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
        return "tags 必须为字符串列表"
    if "track" in ev and ev["track"] is not None and not isinstance(ev["track"], str):
        return "track 必须为字符串"
    if "refs" in ev and ev["refs"] is not None:
        refs = ev["refs"]
        if not isinstance(refs, list) or any(not isinstance(r, str) for r in refs):
            return "refs 必须为字符串列表"
    return None


def _cmd_list(args: argparse.Namespace) -> int:
    root = _resolve_root(args)
    indexed_events, parse_errs = load_events_with_lines(root)
    if parse_errs:
        for e in parse_errs:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1
    filtered: list[tuple[int, dict]] = []
    for idx, (line_no, ev) in enumerate(indexed_events):
        bad_reason = _check_list_event_shape(ev)
        if bad_reason is not None:
            print(f"[WARN] L{line_no}: 跳过格式异常的事件（{bad_reason}）", file=sys.stderr)
            continue
        if args.level and ev["level"] != args.level:
            continue
        if args.tag and args.tag not in ev["tags"]:
            continue
        if args.action and ev["action"] != args.action:
            continue
        if args.track and ev.get("track") != args.track:
            continue
        if args.tool and args.tool.lower() not in ev["tool"].lower():
            continue
        if args.grep and args.grep.lower() not in ev["summary"].lower():
            continue
        filtered.append((idx, ev))

    filtered.sort(key=lambda item: (item[1]["ts"], item[0]), reverse=True)
    shown = filtered[: args.limit]
    for _, ev in shown:
        print(_format_event_line(ev))
    print(f"（共匹配 {len(filtered)} 条，显示 {len(shown)} 条）")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    root = _resolve_root(args)
    issues, stats = validate_all(root)
    if issues:
        print("[FAIL] 日志校验未通过：", file=sys.stderr)
        for item in issues:
            print(f"  - {item}", file=sys.stderr)
        return 1
    stat_detail = ", ".join(f"{k}={v}" for k, v in stats.items() if k != "total")
    print(f"[OK] 日志校验通过：total={stats['total']} ({stat_detail})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=None, help="项目根目录（默认按插件位置或当前工作目录推断）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_tags = sub.add_parser("tags", help="显示受控级别、动作与领域标签词表")
    p_tags.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_tags.set_defaults(func=_cmd_tags)

    p_ren = sub.add_parser("render", help="由 events.jsonl 重新生成 changelog.md")
    p_ren.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_ren.set_defaults(func=_cmd_render)

    p_val = sub.add_parser("validate", help="校验 schema、events.jsonl 与 changelog.md 同步性")
    p_val.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_val.set_defaults(func=_cmd_validate)

    p_add = sub.add_parser("add", help="追加结构化日志事件并自动渲染视图")
    p_add.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_add.add_argument("-l", "--level", required=True, help="影响度级别 (如 M/C，见 log_schema.json)")
    p_add.add_argument("-a", "--action", required=True, help="动作类型")
    p_add.add_argument("-t", "--tags", required=True, help="领域标签，逗号分隔 (1-2 个)")
    p_add.add_argument("-m", "--summary", required=True, help="一句话摘要")
    p_add.add_argument("--tool", default=os.environ.get("AI_TOOL_NAME", ""), help="执行工具名称（必填，或设环境变量 AI_TOOL_NAME）")
    p_add.add_argument("--refs", help="关联引用，逗号分隔")
    p_add.add_argument("--track", default="", help="可选：事件分组标签（仅附加于事件记录）")
    p_add.add_argument("--ts", help="北京时间 YYYY-MM-DD HH:MM（默认当前时间）")
    p_add.add_argument("--render", action="store_true", help="追加后立即刷新 changelog.md（默认已开启）")
    p_add.add_argument("--no-render", action="store_true", help="仅追加底账，暂不刷新 changelog.md")
    p_add.set_defaults(func=_cmd_add)

    p_list = sub.add_parser("list", help="按级别/标签/动作/关键词检索历史事件")
    p_list.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_list.add_argument("-l", "--level", help="按级别过滤")
    p_list.add_argument("-t", "--tag", help="按领域标签过滤")
    p_list.add_argument("-a", "--action", help="按动作类型过滤")
    p_list.add_argument("--track", help="按分组标签过滤")
    p_list.add_argument("--tool", help="按工具名子串过滤")
    p_list.add_argument("--grep", help="按摘要关键词过滤")
    p_list.add_argument("-n", "--limit", type=int, default=30, help="最多显示条数")
    p_list.set_defaults(func=_cmd_list)

    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
