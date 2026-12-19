#!/usr/bin/env python3
"""CLI entrypoint for Stardew Valley Mod Auto-Classifier & Reorganizer (Dry-Run + Safe Execute + Rollback)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from stardew_sorter.classifier import ModClassifier
from stardew_sorter.executor import execute_copy_plan, rollback_from_manifest
from stardew_sorter.models import Category
from stardew_sorter.report_html import write_html_report, write_plan_json

PROJECT_ROOT = Path(__file__).resolve().parent


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="星露谷物语美化 Mod 自动分类与旧目录重组工具（预演 / 安全复制 / 一键回滚）"
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        default=None,
        help="一个或多个待整理的源文件夹路径",
    )
    parser.add_argument(
        "--vanilla",
        default=str(PROJECT_ROOT / "vanilla"),
        help="已解包的星露谷原版素材目录（默认使用项目根目录 vanilla/）",
    )
    parser.add_argument(
        "--game-mods",
        default=None,
        help="可选：游戏 Mods 目录路径，用于自动学习已安装的自制 NPC 名称",
    )
    parser.add_argument(
        "--report",
        default=str(PROJECT_ROOT / "output_preview" / "report.html"),
        help="输出 HTML 可视化预演报告路径（默认 output_preview/report.html）",
    )
    parser.add_argument(
        "--no-translate",
        action="store_true",
        help="跳过调用子代理批量翻译韩文备注（仅复用已有本地缓存，纯离线运行）",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="执行安全复制（必须同时指定 --output 目标目录；绝不修改或删除源文件）",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="安全复制的目标输出目录（仅与 --execute 搭配使用）",
    )
    parser.add_argument(
        "--keep-duplicates",
        action="store_true",
        help="执行复制时保留完全一致的重复副本（默认自动跳过重复副本）",
    )
    parser.add_argument(
        "--overrides",
        default=None,
        help="可选：从 report.html 导出的人工修正清单 overrides.json 路径",
    )
    parser.add_argument(
        "--rollback",
        default=None,
        help="按撤销清单 JSON 文件（run_*_manifest.json）一键回滚那次复制",
    )
    args = parser.parse_args(argv)

    # Mode A: Rollback
    if args.rollback:
        mpath = Path(args.rollback).resolve()
        print("==========================================")
        print(" 星露谷 Mod 分类引擎 — 按撤销清单回滚")
        print("==========================================")
        print(f" 清单文件: {mpath}")
        summary = rollback_from_manifest(mpath)
        print(f" 目标目录: {summary.target_dir}")
        print(f" 已撤回文件: {summary.removed_files}")
        print(f" 已撤回模组目录: {summary.removed_dirs}")
        print(f" 已不存在(跳过): {summary.missing_already}")
        if summary.errors:
            print(f" 错误 ({len(summary.errors)}):")
            for err in summary.errors:
                print(f"   - {err}")
            return 1
        print("[完成] 回滚完成，所有源文件未受任何影响。")
        return 0

    # Mode B/C: Scan (Dry-Run or Execute)
    if not args.sources:
        parser.error("请通过 --sources 指定至少一个源文件夹（或使用 --rollback 回滚）")
    if args.execute and not args.output:
        parser.error("启用 --execute 安全复制时，必须通过 --output 指定新的目标输出目录")

    sources = [Path(s) for s in args.sources]
    missing = [s for s in sources if not s.exists()]
    if missing:
        print(f"[错误] 找不到源路径: {', '.join(str(m) for m in missing)}", file=sys.stderr)
        return 2

    report_path = Path(args.report).resolve()
    thumb_dir = report_path.parent / "thumbs"
    plan_json_path = report_path.parent / "plan.json"

    vanilla_path = Path(args.vanilla) if args.vanilla else None
    game_mods_path = Path(args.game_mods) if args.game_mods else None

    mode_label = "安全复制执行 (Execute)" if args.execute else "只读预演扫描 (Dry-Run)"
    print("==========================================")
    print(f" 星露谷 Mod 分类引擎 — {mode_label}")
    print("==========================================")
    print(f" 源目录: {', '.join(str(s.resolve()) for s in sources)}")
    print(f" 原版库: {vanilla_path.resolve() if vanilla_path and vanilla_path.exists() else '未启用'}")
    if game_mods_path and game_mods_path.exists():
        print(f" 游戏 Mods: {game_mods_path.resolve()}")
    print(f" 韩文翻译备注: {'仅复用本地缓存' if args.no_translate else '开启（DeepSeek 批量打包 + 缓存）'}")
    print(" 正在扫描、解压、离线解包 XNB 并智能归类...")

    classifier = ModClassifier(
        vanilla_dir=vanilla_path,
        game_mods_dir=game_mods_path,
        enable_translation=not args.no_translate,
    )
    if classifier.learned_custom_npcs_count > 0:
        print(f" 已从游戏 Mods 目录自动学习 {classifier.learned_custom_npcs_count} 位自制 NPC！")

    report = classifier.scan(sources=sources, thumb_dir=thumb_dir)

    write_plan_json(report, plan_json_path)
    write_html_report(report, report_path)

    print("\n--- 分类汇总 ---")
    for cat in Category.ALL_ORDER:
        cnt = report.stats_by_category.get(cat, 0)
        if cnt > 0 or cat == Category.NEEDS_REVIEW:
            print(f"  {cat:<18s}: {cnt:4d}")
    print("----------------")
    print(f"  总识别条目      : {len(report.items)}")
    print(f"  纯数字开盲盒    : {report.unknown_number_count}")
    print(f"  重复副本提醒    : {report.duplicate_count}")
    print(f"  乱码自动还原    : {report.mojibake_fixed_count}")
    print(f"  XNB 离线解包    : {report.xnb_unpacked_count}")
    print(f"  压缩包自动解压  : {report.archives_extracted_count}")
    print(f"\n[完成] HTML 预演报告已生成: {report_path}")
    print(f"[完成] 结构化预演清单:      {plan_json_path}")

    if args.execute:
        target_dir = Path(args.output).resolve()
        skip_dups = not args.keep_duplicates
        overrides_path = Path(args.overrides).resolve() if args.overrides else None
        if overrides_path is None and (report_path.parent / "overrides.json").is_file():
            overrides_path = report_path.parent / "overrides.json"
        print("\n==========================================")
        print(f" 开始安全复制到: {target_dir}")
        print(f" 重复副本策略:   {'自动跳过完全一致的副本' if skip_dups else '全部保留（自动防撞名）'}")
        if overrides_path and overrides_path.is_file():
            print(f" 人工修正清单:   {overrides_path}")
        print("==========================================")
        exec_summary = execute_copy_plan(
            report=report,
            target_dir=target_dir,
            skip_duplicates=skip_dups,
            overrides_path=overrides_path,
        )
        print(f"  已复制散装文件  : {exec_summary.copied_files}")
        print(f"  已复制完整模组  : {exec_summary.copied_dirs}")
        print(f"  已跳过重复副本  : {exec_summary.skipped_duplicates}")
        print(f"  人工忽略跳过    : {exec_summary.skipped_ignored}")
        print(f"  应用人工修正    : {exec_summary.applied_overrides}")
        print(f"  复制出错数      : {exec_summary.errors}")
        print(f"\n[完成] 撤销清单 (JSON): {exec_summary.manifest_json}")
        print(f"[完成] 撤销清单 (CSV):  {exec_summary.manifest_csv}")
        return 1 if exec_summary.errors else 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
