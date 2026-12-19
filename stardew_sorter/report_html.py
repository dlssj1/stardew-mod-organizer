"""Interactive offline HTML visual preview report generator with Folder Browser + Interactive Override Editor."""

from __future__ import annotations

import hashlib
import html
import json
import os
from datetime import datetime
from pathlib import Path

from .models import Category, ClassifiedItem, ScanReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALIAS_FILE = PROJECT_ROOT / "data" / "npc_aliases.json"

CAT_COLORS = {
    Category.FRAMEWORK: "#0f766e",
    Category.UTILITY: "#4f46e5",
    "03_美化外观": "#d946ef",
    Category.PORTRAIT: "#d946ef",
    Category.SPRITE: "#8b5cf6",
    Category.FARMER_BODY_BABY: "#ec4899",
    Category.CLOTHING_FS: "#e11d48",
    Category.FURNITURE_INTERIOR: "#d97706",
    Category.CRAFTABLES_FACILITIES: "#b45309",
    Category.PLANTS_TREES_CROPS: "#22c55e",
    Category.BUILDINGS_FARM: "#ea580c",
    Category.MAPS_TERRAIN: "#16a34a",
    Category.TOOLS_WEAPONS: "#6366f1",
    Category.OBJECTS_FISH: "#0ea5e9",
    Category.ANIMALS_PETS_MONSTERS: "#0d9488",
    Category.UI_INTERFACE: "#0284c7",
    Category.MIXED_PACK: "#7c3aed",
    "04_新增内容与玩法": "#059669",
    Category.CROPS_RECIPES: "#65a30d",
    Category.CUSTOM_NPC_MOD: "#059669",
    Category.DIALOGUE_EVENTS: "#2563eb",
    Category.VANILLA_BACKUP: "#64748b",
    Category.NEEDS_REVIEW: "#dc2626",
    "__IGNORE__": "#9ca3af",
}


def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def _rel_uri(target: Path | None, base_dir: Path) -> str:
    if not target or not target.is_file():
        return ""
    try:
        return os.path.relpath(target, base_dir).replace("\\", "/")
    except ValueError:
        return target.as_uri()


GROUP_ORDER = [
    "原版",
    "SVE",
    "里奇赛德村",
    "东斯卡普",
    "七宗罪(SDS)",
    "自制NPC",
    "多人合集",
]


def _load_npc_picker_list() -> list[dict]:
    """Load compact NPC directory list from data/npc_aliases.json, sorted A-Z inside each mod group."""
    if not DEFAULT_ALIAS_FILE.is_file():
        return []
    try:
        data = json.loads(DEFAULT_ALIAS_FILE.read_text(encoding="utf-8"))
        out = []
        seen = set()
        for entry in data.get("npcs") or []:
            cid = str(entry.get("id") or "").strip()
            zh = str(entry.get("zh") or cid).strip()
            grp = str(entry.get("group") or "原版").strip()
            if not cid or cid.lower() in seen:
                continue
            seen.add(cid.lower())
            folder = f"{cid}_{zh}" if zh and zh != cid else cid
            aliases = " ".join(str(x) for x in (entry.get("aliases") or []) + (entry.get("ko") or []))
            out.append({
                "id": cid,
                "zh": zh,
                "group": grp,
                "folder": folder,
                "search": f"{cid} {zh} {grp} {aliases}".lower(),
            })
        grp_rank = {g: i for i, g in enumerate(GROUP_ORDER)}
        out.sort(key=lambda x: (grp_rank.get(x["group"], 99), x["id"].lower()))
        return out
    except Exception:
        return []


def _item_to_json_dict(it: ClassifiedItem, report_dir: Path) -> dict:
    return {
        "id": it.item_id,
        "kind": it.item_kind,
        "display_name": it.display_name,
        "original_name": it.original_name,
        "category": it.category,
        "category_color": CAT_COLORS.get(it.category, "#475569"),
        "confidence": it.confidence,
        "reason": it.reason,
        "proposed_rel_path": it.proposed_rel_path,
        "source_path": str(it.source_path),
        "archive_origin": it.archive_origin or "",
        "npc_group": it.npc.group if it.npc else "",
        "npc_folder": it.npc.folder_name if it.npc else "",
        "post_id": it.source_post_id or "",
        "from_unknown_number": it.from_unknown_number,
        "mojibake_from": it.mojibake_restored_from or "",
        "framework": it.mod_framework or "",
        "manifest_name": it.mod_manifest_name or "",
        "author": it.mod_author or "",
        "ko_source": it.ko_note_source or "",
        "zh_translation": it.zh_translation or "",
        "image_size": f"{it.image_size[0]}×{it.image_size[1]}" if it.image_size else "",
        "thumb": _rel_uri(it.thumbnail_path, report_dir),
        "full_img": _rel_uri(it.preview_full_path, report_dir),
        "duplicate_of": it.duplicate_of or "",
        "duplicate_group": it.duplicate_group or "",
        "file_count": it.file_count,
        "size_str": _fmt_size(it.size_bytes),
        "size_bytes": it.size_bytes,
    }


def write_plan_json(report: ScanReport, output_json: Path) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    report_dir = output_json.parent
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "sources": [str(s) for s in report.sources],
        "stats": {
            "total": len(report.items),
            "by_category": report.stats_by_category,
            "duplicates": report.duplicate_count,
            "unknown_numbers": report.unknown_number_count,
            "mojibake_fixed": report.mojibake_fixed_count,
            "xnb_unpacked": report.xnb_unpacked_count,
            "archives_extracted": report.archives_extracted_count,
        },
        "warnings": report.warnings,
        "items": [_item_to_json_dict(it, report_dir) for it in report.items],
    }
    output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_html_report(report: ScanReport, output_html: Path) -> Path:
    output_html = Path(output_html)
    output_html.parent.mkdir(parents=True, exist_ok=True)
    report_dir = output_html.parent

    items_data = [_item_to_json_dict(it, report_dir) for it in report.items]
    items_json = json.dumps(items_data, ensure_ascii=False).replace("</", "<\\/")
    npc_list_json = json.dumps(_load_npc_picker_list(), ensure_ascii=False).replace("</", "<\\/")
    cat_order_json = json.dumps(Category.ALL_ORDER, ensure_ascii=False)
    top_groups_json = json.dumps(Category.TOP_GROUPS, ensure_ascii=False)
    legacy_cat_map_json = json.dumps(Category.LEGACY_CATEGORY_MAP, ensure_ascii=False)
    cat_colors_json = json.dumps(CAT_COLORS, ensure_ascii=False)
    sources_json = json.dumps([str(s) for s in report.sources], ensure_ascii=False).replace("</", "<\\/")

    storage_sig = hashlib.sha1("|".join(sorted(str(s) for s in report.sources)).encode("utf-8")).hexdigest()[:12]
    storage_key = f"sdv_sorter_overrides::{storage_sig}"

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sources_html = "、".join(f"<code>{html.escape(str(s))}</code>" for s in report.sources)
    warnings_html = ""
    if report.warnings:
        w_lis = "".join(f"<li>{html.escape(w)}</li>" for w in report.warnings)
        warnings_html = f'<div class="warn-box"><strong>⚠️ 扫描提示（{len(report.warnings)}）：</strong><ul>{w_lis}</ul></div>'

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>星露谷 Mod 分类预演报告（交互审核版）</title>
<style>
  :root {{
    --bg: #f6f4ef;
    --card: #ffffff;
    --border: #e5e0d5;
    --text: #2c2823;
    --muted: #6e675f;
    --accent: #3b7a57;
    --accent-soft: #e8f5ee;
    --danger: #dc2626;
    --warn: #d97706;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: "Microsoft YaHei", "PingFang SC", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
    padding-bottom: 72px;
  }}
  header {{
    background: linear-gradient(135deg, #2d5a3f 0%, #447c58 100%);
    color: #fff;
    padding: 18px 28px;
    box-shadow: 0 2px 10px rgba(0,0,0,0.08);
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }}
  header h1 {{ margin: 0 0 4px; font-size: 21px; font-weight: 700; }}
  header .sub {{ font-size: 12.5px; opacity: 0.92; }}
  header code {{ background: rgba(255,255,255,0.16); padding: 2px 6px; border-radius: 4px; font-size: 12px; }}
  .header-actions {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .hdr-btn {{
    border: 1px solid rgba(255,255,255,0.35);
    background: rgba(255,255,255,0.14);
    color: #fff;
    padding: 7px 12px;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    transition: background .12s;
  }}
  .hdr-btn:hover {{ background: rgba(255,255,255,0.26); }}
  .hdr-btn.export-btn {{ background: #f59e0b; border-color: #fbbf24; color: #1c1917; }}
  .hdr-btn.export-btn:hover {{ background: #fbbf24; }}

  .container {{ max-width: 1460px; margin: 0 auto; padding: 16px 24px 56px; }}

  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px;
    margin-bottom: 14px;
  }}
  .kpi {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 14px;
    cursor: pointer;
    transition: transform .12s, box-shadow .12s, border-color .12s;
  }}
  .kpi:hover {{ transform: translateY(-2px); box-shadow: 0 4px 12px rgba(0,0,0,0.06); border-color: var(--accent); }}
  .kpi .num {{ font-size: 24px; font-weight: 800; line-height: 1.15; }}
  .kpi .lbl {{ font-size: 12px; color: var(--muted); margin-top: 3px; }}
  .kpi.danger .num {{ color: var(--danger); }}
  .kpi.warn .num {{ color: var(--warn); }}
  .kpi.green .num {{ color: var(--accent); }}
  .kpi.blue .num {{ color: #2563eb; }}

  .warn-box {{
    background: #fffbeb;
    border: 1px solid #fcd34d;
    border-radius: 10px;
    padding: 10px 14px;
    margin-bottom: 14px;
    font-size: 13px;
  }}
  .warn-box ul {{ margin: 6px 0 0 18px; padding: 0; }}

  .toolbar {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 15px;
    margin-bottom: 12px;
    position: sticky;
    top: 8px;
    z-index: 25;
    box-shadow: 0 2px 10px rgba(0,0,0,0.05);
  }}
  .toolbar-row {{ display: flex; flex-wrap: wrap; gap: 7px; align-items: center; }}
  .toolbar-row + .toolbar-row {{ margin-top: 9px; padding-top: 9px; border-top: 1px dashed var(--border); }}
  .search-input {{
    flex: 1 1 240px;
    padding: 7px 11px;
    border: 1px solid #d5cfc3;
    border-radius: 8px;
    font-size: 13.5px;
    outline: none;
  }}
  .search-input:focus {{ border-color: var(--accent); box-shadow: 0 0 0 2px rgba(59,122,87,0.15); }}

  .view-switch {{
    display: inline-flex;
    border: 1px solid #d5cfc3;
    border-radius: 8px;
    overflow: hidden;
    background: #faf9f6;
  }}
  .view-btn {{
    border: none;
    background: transparent;
    padding: 6px 10px;
    font-size: 12.5px;
    cursor: pointer;
    color: var(--text);
    border-right: 1px solid #e5e0d5;
  }}
  .view-btn:last-child {{ border-right: none; }}
  .view-btn:hover {{ background: #f0ede5; }}
  .view-btn.active {{ background: var(--accent); color: #fff; font-weight: 600; }}

  .pill {{
    border: 1px solid var(--border);
    background: #faf9f6;
    color: var(--text);
    border-radius: 999px;
    padding: 4px 10px;
    font-size: 12px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: all .12s;
  }}
  .pill:hover {{ border-color: #999; background: #fff; }}
  .pill.active {{ background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 600; }}
  .pill .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
  .pill.active .dot {{ background: #fff !important; }}

  .toggle-btn {{
    border: 1px solid #d5cfc3;
    background: #fff;
    padding: 6px 9px;
    border-radius: 8px;
    font-size: 12px;
    cursor: pointer;
  }}
  .toggle-btn:hover {{ background: #faf8f3; }}
  .toggle-btn.active {{ background: #fef3c7; border-color: #f59e0b; color: #92400e; font-weight: 600; }}

  .nav-bar {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 9px 14px;
    margin-bottom: 12px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }}
  .nav-left {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }}
  .back-btn {{
    background: var(--accent-soft);
    color: var(--accent);
    border: 1px solid #b7dfc7;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
  }}
  .back-btn:hover:not(:disabled) {{ background: var(--accent); color: #fff; }}
  .back-btn:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  .crumb {{
    background: transparent;
    border: none;
    padding: 4px 7px;
    border-radius: 6px;
    font-size: 13.5px;
    cursor: pointer;
    color: var(--accent);
    font-weight: 600;
  }}
  .crumb:hover {{ background: #f0ede6; }}
  .crumb.current {{ color: var(--text); cursor: default; font-weight: 800; }}
  .crumb.current:hover {{ background: transparent; }}
  .crumb-sep {{ color: #b5aea4; font-weight: 700; }}

  .filter-banner {{
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    color: #1e40af;
    border-radius: 10px;
    padding: 9px 14px;
    margin-bottom: 12px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    font-size: 13px;
  }}
  .clear-btn {{
    background: #2563eb;
    color: #fff;
    border: none;
    border-radius: 6px;
    padding: 5px 11px;
    font-size: 12px;
    cursor: pointer;
    font-weight: 600;
  }}
  .clear-btn:hover {{ background: #1d4ed8; }}

  .section-title {{
    font-size: 14.5px;
    font-weight: 800;
    color: #3f3932;
    margin: 16px 2px 10px;
    display: flex;
    align-items: center;
    gap: 8px;
  }}
  .section-title:first-child {{ margin-top: 2px; }}
  .section-sub {{ font-size: 12px; font-weight: 500; color: var(--muted); }}

  /* Folder Grid */
  .folder-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(248px, 1fr));
    gap: 14px;
    margin-bottom: 16px;
  }}
  .folder-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    overflow: hidden;
    cursor: pointer;
    transition: transform .13s, box-shadow .13s, border-color .13s;
    display: flex;
    flex-direction: column;
  }}
  .folder-card:hover {{
    transform: translateY(-2px);
    box-shadow: 0 8px 20px rgba(0,0,0,0.08);
    border-color: var(--accent);
  }}
  .folder-strip {{ height: 5px; width: 100%; background: var(--accent); }}
  .folder-preview {{
    height: 132px;
    background: repeating-conic-gradient(#f1efe9 0% 25%, #faf9f6 0% 50%) 50% / 14px 14px;
    border-bottom: 1px solid #eeeae0;
    display: grid;
    gap: 2px;
    padding: 4px;
    overflow: hidden;
  }}
  .folder-preview.cnt-1 {{ grid-template-columns: 1fr; grid-template-rows: 1fr; }}
  .folder-preview.cnt-2 {{ grid-template-columns: 1fr 1fr; grid-template-rows: 1fr; }}
  .folder-preview.cnt-3,
  .folder-preview.cnt-4 {{ grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }}
  .folder-preview .cell {{
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    background: rgba(255,255,255,0.55);
    border-radius: 5px;
  }}
  .folder-preview img {{ max-width: 100%; max-height: 100%; object-fit: contain; image-rendering: pixelated; }}
  .folder-empty-icon {{
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    width: 100%; height: 100%; font-size: 38px; color: #9ca3af;
  }}
  .folder-empty-icon span {{ font-size: 11.5px; margin-top: 4px; color: #78716c; }}
  .folder-body {{ padding: 10px 12px; flex: 1; display: flex; flex-direction: column; gap: 5px; }}
  .folder-name {{ font-weight: 800; font-size: 14px; word-break: break-word; display: flex; align-items: flex-start; gap: 5px; }}
  .folder-zh {{ font-size: 12px; color: #15803d; background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 5px; padding: 2px 6px; }}
  .folder-stats {{ font-size: 12px; color: var(--muted); }}
  .folder-mini-badges {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: auto; padding-top: 2px; }}
  .folder-action {{
    border-top: 1px solid #f0ece3;
    background: #faf9f6;
    padding: 7px 10px;
    display: flex;
    align-items: center;
    gap: 6px;
    cursor: default;
  }}
  .folder-action select {{
    width: 100%;
    padding: 4px 6px;
    font-size: 12px;
    border: 1px solid #d5cfc3;
    border-radius: 6px;
    background: #fff;
    cursor: pointer;
  }}

  /* Item Card Grid View */
  .grid-view {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(380px, 1fr));
    gap: 14px;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    transition: box-shadow .12s;
  }}
  .card:hover {{ box-shadow: 0 6px 18px rgba(0,0,0,0.07); }}
  .card.is-review {{ border-color: #fca5a5; background: #fffafa; }}
  .card.is-dup {{ border-left: 4px solid #f59e0b; }}
  .card.is-overridden {{ border-color: #60a5fa; box-shadow: 0 0 0 1px rgba(37,99,235,0.2); }}
  .card.is-ignored {{ opacity: 0.65; background: #f8fafc; }}
  .card-top {{ display: flex; gap: 11px; padding: 11px; }}
  .thumb-box {{
    width: 92px; height: 92px; flex: 0 0 92px; border-radius: 8px;
    background: repeating-conic-gradient(#eee 0% 25%, #fafafa 0% 50%) 50% / 14px 14px;
    border: 1px solid #e5e2db;
    display: flex; align-items: center; justify-content: center;
    overflow: hidden; cursor: pointer;
  }}
  .thumb-box img {{ max-width: 100%; max-height: 100%; object-fit: contain; image-rendering: pixelated; }}
  .thumb-placeholder {{ font-size: 25px; color: #9ca3af; text-align: center; line-height: 1.2; }}
  .thumb-placeholder span {{ display: block; font-size: 11px; margin-top: 2px; }}

  .card-info {{ flex: 1; min-width: 0; }}
  .card-head-row {{ display: flex; align-items: flex-start; gap: 6px; margin-bottom: 4px; }}
  .item-chk {{ width: 16px; height: 16px; margin-top: 2px; cursor: pointer; accent-color: var(--accent); }}
  .card-title {{ font-weight: 700; font-size: 14px; word-break: break-all; flex: 1; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 6px; }}
  .badge {{ font-size: 11px; padding: 2px 6px; border-radius: 5px; font-weight: 600; display: inline-block; }}
  .b-cat {{ color: #fff; }}
  .b-npc {{ background: #ede9fe; color: #5b21b6; }}
  .b-npc.clickable {{ cursor: pointer; transition: filter .12s, box-shadow .12s; }}
  .b-npc.clickable:hover {{ filter: brightness(0.95); box-shadow: 0 0 0 1.5px #a78bfa; }}
  .b-post {{ background: #fef3c7; color: #92400e; }}
  .b-dup {{ background: #ffedd5; color: #c2410c; }}
  .b-fw {{ background: #e0f2fe; color: #0369a1; }}
  .b-fix {{ background: #dcfce7; color: #166534; }}
  .b-ovr {{ background: #dbeafe; color: #1d4ed8; }}
  .b-ign {{ background: #e5e7eb; color: #374151; }}
  .b-conf-high {{ background: #ecfdf5; color: #047857; }}
  .b-conf-medium {{ background: #fefce8; color: #a16207; }}
  .b-conf-low {{ background: #fef2f2; color: #b91c1c; }}

  .zh-note {{
    background: #f0fdf4; border: 1px solid #bbf7d0; color: #14532d;
    border-radius: 6px; padding: 3px 7px; font-size: 12px; margin-bottom: 5px;
  }}
  .reason {{ font-size: 12px; color: #4b5563; }}

  .card-controls {{
    border-top: 1px dashed #ebe6dc;
    padding: 7px 11px;
    background: #f9f8f4;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }}
  .card-controls select {{
    flex: 1 1 150px;
    padding: 4px 6px;
    font-size: 12px;
    border: 1px solid #d5cfc3;
    border-radius: 6px;
    background: #fff;
  }}
  .mini-btn {{
    border: 1px solid #d5cfc3;
    background: #fff;
    color: var(--text);
    padding: 4px 8px;
    border-radius: 6px;
    font-size: 11.5px;
    cursor: pointer;
  }}
  .mini-btn:hover {{ background: #f0ede6; }}
  .mini-btn.undo {{ border-color: #93c5fd; color: #1d4ed8; background: #eff6ff; }}
  .mini-btn.role-btn {{ border-color: #c4b5fd; color: #5b21b6; background: #f5f3ff; }}
  .mini-btn.role-btn:hover {{ background: #ede9fe; }}
  .mini-btn.keep-btn {{ border-color: #f59e0b; color: #92400e; background: #fffbeb; font-weight: 700; }}
  .mini-btn.keep-btn:hover {{ background: #fef3c7; }}
  .dup-ignore-btn {{
    padding: 7px 12px;
    border: 1px solid #d97706;
    background: #fffbeb;
    color: #92400e;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
  }}
  .dup-ignore-btn:hover {{ background: #fef3c7; }}

  .card-paths {{
    border-top: 1px solid #f0ece3;
    padding: 8px 11px;
    background: #fcfbf9;
    font-size: 11.5px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .path-line {{ word-break: break-all; }}
  .path-line strong {{ color: var(--muted); font-weight: 600; margin-right: 4px; }}
  .dest-path {{ color: #166534; font-weight: 600; }}
  .src-path {{ color: #6b7280; }}

  /* Table View */
  table.list-table {{
    width: 100%; border-collapse: collapse; background: var(--card);
    border: 1px solid var(--border); border-radius: 10px; overflow: hidden; font-size: 12px;
  }}
  table.list-table th {{ background: #f3f0e8; text-align: left; padding: 9px 8px; border-bottom: 1px solid var(--border); font-weight: 700; }}
  table.list-table td {{ padding: 7px 8px; border-bottom: 1px solid #f0ece3; vertical-align: top; word-break: break-all; }}
  table.list-table tr:hover {{ background: #faf8f3; }}
  table.list-table tr.is-review {{ background: #fff5f5; }}
  table.list-table tr.is-overridden {{ background: #eff6ff; }}
  .mini-thumb {{ width: 48px; height: 48px; object-fit: contain; image-rendering: pixelated; background: #f5f5f5; border: 1px solid #e5e2db; border-radius: 6px; cursor: pointer; }}

  /* Floating Batch Bar */
  .batch-bar {{
    display: none;
    position: fixed;
    bottom: 16px;
    left: 50%;
    transform: translateX(-50%);
    background: #1f2937;
    color: #fff;
    padding: 10px 16px;
    border-radius: 12px;
    box-shadow: 0 10px 30px rgba(0,0,0,0.3);
    z-index: 60;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    max-width: 95vw;
    font-size: 13px;
  }}
  .batch-bar.open {{ display: flex; }}
  .batch-bar select {{ padding: 5px 8px; border-radius: 6px; border: none; font-size: 12.5px; }}
  .batch-btn {{
    border: none; padding: 6px 11px; border-radius: 6px; font-size: 12.5px; font-weight: 700; cursor: pointer;
  }}
  .batch-btn.apply {{ background: #22c55e; color: #052e16; }}
  .batch-btn.ign {{ background: #94a3b8; color: #0f172a; }}
  .batch-btn.undo {{ background: #60a5fa; color: #0f172a; }}
  .batch-btn.cancel {{ background: transparent; color: #cbd5e1; border: 1px solid #475569; }}

  /* Modals */
  .modal-bg {{
    display: none; position: fixed; inset: 0; background: rgba(15, 23, 42, 0.72);
    z-index: 100; align-items: center; justify-content: center; padding: 20px;
  }}
  .modal-bg.open {{ display: flex; }}
  .modal-box {{
    background: #fff; border-radius: 14px; max-width: 92vw; max-height: 90vh;
    display: flex; flex-direction: column; overflow: hidden; box-shadow: 0 20px 50px rgba(0,0,0,0.35);
  }}
  .modal-head {{
    padding: 12px 16px; border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: center; gap: 16px;
  }}
  .modal-body {{
    padding: 16px; overflow: auto; text-align: center;
    background: repeating-conic-gradient(#eaeaea 0% 25%, #fff 0% 50%) 50% / 18px 18px;
  }}
  .modal-body img {{ max-width: 100%; max-height: 68vh; image-rendering: pixelated; }}
  .modal-foot {{ padding: 10px 16px; border-top: 1px solid var(--border); font-size: 12.5px; color: var(--muted); }}
  .close-btn {{ background: #ef4444; color: #fff; border: none; border-radius: 6px; padding: 5px 12px; cursor: pointer; font-weight: 700; }}

  /* Role Picker Modal */
  .role-box {{ width: 600px; max-width: 95vw; background: #fff; border-radius: 14px; overflow: hidden; display: flex; flex-direction: column; max-height: 86vh; }}
  .role-body {{ padding: 14px 18px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; }}
  .role-group-pills {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .role-list {{ max-height: 310px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; }}
  .role-grp-hdr {{
    position: sticky; top: 0; background: #f3f0e8; color: #3f3932;
    font-size: 12px; font-weight: 800; padding: 5px 12px; border-bottom: 1px solid var(--border);
  }}
  .role-opt {{
    padding: 7px 12px; border-bottom: 1px solid #f2efe8; cursor: pointer;
    display: flex; justify-content: space-between; align-items: center; font-size: 13px;
  }}
  .role-opt:hover {{ background: #e8f5ee; }}
  .role-custom-panel {{
    background: #faf9f6; border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 12px; display: flex; flex-direction: column; gap: 8px;
  }}
  .role-custom-label {{ font-size: 12px; color: var(--muted); font-weight: 600; }}
  .role-custom-row {{ display: flex; gap: 8px; align-items: center; width: 100%; }}
  .role-custom-row select {{
    flex: 0 0 auto; padding: 8px 10px; border: 1px solid #d5cfc3; border-radius: 7px;
    font-size: 13px; background: #fff; color: var(--text);
  }}
  .role-custom-row input {{
    flex: 1 1 auto; min-width: 0; padding: 8px 12px; border: 1px solid #d5cfc3;
    border-radius: 7px; font-size: 13px; color: var(--text); background: #fff;
  }}
  .role-custom-row input:focus {{ border-color: var(--accent); outline: none; box-shadow: 0 0 0 2px rgba(59,122,87,0.15); }}
  .role-custom-actions {{ display: flex; gap: 8px; justify-content: flex-end; flex-wrap: wrap; }}

  .toast {{
    position: fixed; top: 18px; right: 20px; background: #1f2937; color: #fff;
    padding: 9px 16px; border-radius: 8px; font-size: 13px; z-index: 200;
    box-shadow: 0 6px 20px rgba(0,0,0,0.25); opacity: 0; pointer-events: none; transition: opacity .2s;
  }}
  .toast.show {{ opacity: 1; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>🌾 星露谷物语美化 Mod 分类预演报告（交互审核版）</h1>
    <div class="sub">
      生成时间：{now_str} ｜ 扫描源目录：{sources_html} ｜ <strong>当前为只读预演，改完分类导出 overrides.json 即可在桌面工具中一键生效</strong>
    </div>
  </div>
  <div class="header-actions">
    <button id="btnExportOvr" class="hdr-btn export-btn" onclick="exportOverrides()">💾 导出人工修正清单 (0)</button>
    <button class="hdr-btn" onclick="document.getElementById('importFile').click()">📂 导入修正清单</button>
    <input id="importFile" type="file" accept=".json" style="display:none" onchange="importOverrides(event)" />
    <button class="hdr-btn" onclick="clearAllOverrides()">🧹 清空修正</button>
  </div>
</header>

<div class="container">
  {warnings_html}

  <div class="kpi-grid" id="kpiGrid"></div>

  <div class="toolbar">
    <div class="toolbar-row">
      <input id="searchBox" class="search-input" type="text" placeholder="🔍 跨目录搜索文件名、角色（如 阿比 / Emily）、帖子编号、中文备注、判断依据..." />
      <button id="btnUnknown" class="toggle-btn" onclick="toggleFlag('unknown')">🎁 纯数字盲盒</button>
      <button id="btnDup" class="toggle-btn" onclick="toggleFlag('dup')">♻️ 重复文件</button>
      <button id="btnIgnoreAllDups" class="dup-ignore-btn" onclick="onClickIgnoreDupsBtn()" title="保留每组主本，一键忽略所有重复副本（可随时一键取消）">♻️ 一键忽略所有重复副本</button>
      <button id="btnKo" class="toggle-btn" onclick="toggleFlag('ko')">🇰🇷 韩文翻译</button>
      <button id="btnMod" class="toggle-btn" onclick="toggleFlag('mod')">📦 完整Mod</button>
      <button id="btnOvr" class="toggle-btn" onclick="toggleFlag('ovr')">✏️ 已人工修正</button>
      <div class="view-switch">
        <button id="vFolder" class="view-btn active" onclick="setView('folder')">📁 文件夹视图</button>
        <button id="vCard" class="view-btn" onclick="setView('card')">🖼️ 平铺卡片</button>
        <button id="vTable" class="view-btn" onclick="setView('table')">📋 列表视图</button>
      </div>
    </div>
    <div class="toolbar-row" id="catPills"></div>
  </div>

  <div id="navBar" class="nav-bar" style="display:none;"></div>
  <div id="filterBanner" class="filter-banner" style="display:none;"></div>
  <div id="contentArea"></div>
</div>

<!-- Floating Batch Action Bar -->
<div id="batchBar" class="batch-bar">
  <span id="batchCount">已选 0 项</span>
  <select id="batchCatSelect"></select>
  <button class="batch-btn apply" onclick="applyBatchCategory()">应用分类</button>
  <button class="batch-btn ign" onclick="applyBatchIgnore()">🚫 批量设为忽略</button>
  <button class="batch-btn undo" onclick="applyBatchUndo()">↩️ 批量撤销修正</button>
  <button class="batch-btn cancel" onclick="clearSelection()">取消勾选</button>
</div>

<!-- Lightbox Image Modal -->
<div id="modal" class="modal-bg" onclick="if(event.target===this) closeModal()">
  <div class="modal-box">
    <div class="modal-head">
      <strong id="modalTitle">预览</strong>
      <button class="close-btn" onclick="closeModal()">关闭</button>
    </div>
    <div class="modal-body"><img id="modalImg" src="" alt="preview" /></div>
    <div class="modal-foot" id="modalFoot"></div>
  </div>
</div>

<!-- Searchable Role Picker Modal -->
<div id="roleModal" class="modal-bg" onclick="if(event.target===this) closeRoleModal()">
  <div class="role-box">
    <div class="modal-head">
      <strong id="roleModalTitle">选择归属角色</strong>
      <button class="close-btn" onclick="closeRoleModal()">取消</button>
    </div>
    <div class="role-body">
      <input id="roleSearch" class="search-input" type="text" placeholder="🔍 输入中文名、英文名或外号搜索角色（如 塞巴 / Sebastian / Arvey / Blair）..." oninput="renderRoleOptions()" />
      <div id="roleGroupPills" class="role-group-pills"></div>
      <div id="roleList" class="role-list"></div>
      <div class="role-custom-panel">
        <div class="role-custom-label">自定义 / 词典外角色名（已自动带出清洗后名称，可直接编辑或补充中文名）：</div>
        <div class="role-custom-row">
          <select id="customNpcGroup" title="选择归属模组分组">
            <option value="自制NPC">自制NPC</option>
            <option value="里奇赛德村">里奇赛德村</option>
            <option value="七宗罪(SDS)">七宗罪(SDS)</option>
            <option value="SVE">SVE</option>
            <option value="东斯卡普">东斯卡普</option>
            <option value="原版">原版</option>
          </select>
          <input id="customNpcInput" type="text" placeholder="输入角色名（如 Arvey 或 Mina_米娜）" />
        </div>
        <div class="role-custom-actions">
          <button class="mini-btn" onclick="confirmSharedRole()">👥 归入合集与通用</button>
          <button class="clear-btn" onclick="confirmCustomRole()">✅ 确认归入所选分组</button>
        </div>
      </div>
    </div>
  </div>
</div>

<div id="toast" class="toast"></div>

<script>
const RAW_ITEMS = {items_json};
const NPC_LIST = {npc_list_json};
const CAT_ORDER = {cat_order_json};
const CAT_SET = new Set(CAT_ORDER);
const TOP_GROUPS = {top_groups_json};
const LEGACY_CAT_MAP = {legacy_cat_map_json};
const CAT_COLOR_MAP = {cat_colors_json};
const REPORT_SOURCES = {sources_json};
const STORAGE_KEY = "{storage_key}";
const STATIC_XNB_CNT = {report.xnb_unpacked_count};
const STATIC_ARCH_CNT = {report.archives_extracted_count};

const CHAR_CATS = new Set(["{Category.PORTRAIT}", "{Category.SPRITE}"]);
const ROLE_CATS = new Set(["{Category.PORTRAIT}", "{Category.SPRITE}", "{Category.DIALOGUE_EVENTS}"]);
const GROUP_ORDER = ["原版", "SVE", "里奇赛德村", "东斯卡普", "七宗罪(SDS)", "自制NPC", "多人合集"];
const GROUP_SET = new Set(GROUP_ORDER);
const ROLE_PICKER_GROUPS = ["原版", "SVE", "里奇赛德村", "东斯卡普", "七宗罪(SDS)"];
const IGNORE_CAT = "__IGNORE__";
const IGNORE_BUCKET_NAME = "🚫_已忽略不复制";

function getCatInfo(parts) {{
  if (parts.length >= 2) {{
    const two = parts[0] + "/" + parts[1];
    if (CAT_SET.has(two)) return {{ cat: two, depth: 2 }};
  }}
  if (parts.length >= 1 && CAT_SET.has(parts[0])) return {{ cat: parts[0], depth: 1 }};
  return {{ cat: "", depth: 0 }};
}}

// Lookup maps from NPC dictionary so mod group tags are NEVER missed
const NPC_BY_FOLDER = new Map();
const NPC_BY_ID = new Map();
for (const n of NPC_LIST) {{
  NPC_BY_FOLDER.set(n.folder.toLowerCase(), n);
  NPC_BY_ID.set(n.id.toLowerCase(), n);
}}
let rolePickerGroupFilter = "ALL";

function inferNpcGroup(explicitGroup, relPath, npcFolder) {{
  if (explicitGroup && GROUP_SET.has(explicitGroup)) return explicitGroup;
  const parts = String(relPath || "").split("/").filter(Boolean);
  const ci = getCatInfo(parts);
  if (CHAR_CATS.has(ci.cat) && parts.length >= ci.depth + 2 && GROUP_SET.has(parts[ci.depth])) {{
    return parts[ci.depth];
  }}
  if (npcFolder) {{
    const hit = NPC_BY_FOLDER.get(npcFolder.toLowerCase()) || NPC_BY_ID.get(npcFolder.split("_")[0].toLowerCase());
    if (hit && hit.group) return hit.group;
  }}
  if (parts.length >= ci.depth + 1) {{
    const cand = parts[ci.depth];
    const hit = NPC_BY_FOLDER.get(cand.toLowerCase()) || NPC_BY_ID.get(cand.split("_")[0].toLowerCase());
    if (hit && hit.group) return hit.group;
  }}
  return explicitGroup || "";
}}

function cleanNameForRoleInput(rawName) {{
  let s = String(rawName || "").trim();
  s = s.replace(/\\.(png|xnb|json|tbin|tmx|zip|7z|rar)$/i, "");
  s = s.replace(/^(?:\\[[^\\]]*\\]|【[^】]*】|\\s)+/, "");
  s = s.replace(/_?\\[\\d+\\]$/, "");
  s = s.replace(/(?:[\\s_\\-]*\\([^\\)]*\\)[\\s_\\-]*)+$/, "");
  s = s.replace(/(?:[\\s_\\-\\.]+(?:winter|beach|spring|summer|fall|autumn|islandsouth_water|islandsouth|island|water|flowerdance|festival|wedding|hospital|joja|hd|2x|4x|portrait|portraits|sprite|sprites|dialogue|ko-kr|zh-cn|c|톤다운|장발|단발))+$/i, "");
  return s.replace(/^[\\s_\\-\\.]+|[\\s_\\-\\.]+$/g, "") || String(rawName || "").trim();
}}

function normalizeLegacyOverride(entry) {{
  if (!entry || typeof entry !== "object") return entry;
  if (entry.action === "ignore" || entry.category === IGNORE_CAT) return entry;
  const out = {{ ...entry }};
  if (out.category && LEGACY_CAT_MAP[out.category]) {{
    out.category = LEGACY_CAT_MAP[out.category];
  }}
  let folder = String(out.npc_folder || "").trim();
  let grp = String(out.npc_group || "").trim();
  let rel = String(out.proposed_rel_path || "");
  let relParts = rel.split("/").filter(Boolean);

  if (relParts.length >= 2 && LEGACY_CAT_MAP[relParts[0] + "/" + relParts[1]]) {{
    relParts = [...LEGACY_CAT_MAP[relParts[0] + "/" + relParts[1]].split("/"), ...relParts.slice(2)];
    rel = relParts.join("/");
  }} else if (relParts.length >= 1 && LEGACY_CAT_MAP[relParts[0]]) {{
    relParts = [...LEGACY_CAT_MAP[relParts[0]].split("/"), ...relParts.slice(1)];
    rel = relParts.join("/");
  }}

  if (grp && !GROUP_SET.has(grp)) {{
    grp = "自制NPC";
  }}

  const ci = getCatInfo(relParts);
  const d = ci.depth || 1;
  if (folder) {{
    const byExact = NPC_BY_FOLDER.get(folder.toLowerCase());
    const byId = !byExact ? NPC_BY_ID.get(folder.toLowerCase()) : null;
    if (byId && byId.folder && byId.folder !== folder) {{
      if (!grp || grp === byId.group || byId.group === "七宗罪(SDS)") {{
        if (!grp) grp = byId.group;
        if (CHAR_CATS.has(ci.cat) && relParts.length >= d + 2 && relParts[d + 1].toLowerCase() === folder.toLowerCase()) {{
          relParts[d + 1] = byId.folder;
          rel = relParts.join("/");
        }} else if (ci.cat === "{Category.DIALOGUE_EVENTS}" && relParts.length >= d + 1 && relParts[d].toLowerCase() === folder.toLowerCase()) {{
          relParts[d] = byId.folder;
          rel = relParts.join("/");
        }}
        folder = byId.folder;
      }}
    }}
  }} else if (CHAR_CATS.has(ci.cat) && relParts.length >= d + 2) {{
    const segFolder = relParts[d + 1];
    const byId = !NPC_BY_FOLDER.has(segFolder.toLowerCase()) ? NPC_BY_ID.get(segFolder.toLowerCase()) : null;
    if (byId && byId.folder && byId.folder !== segFolder && (relParts[d] === byId.group || byId.group === "七宗罪(SDS)")) {{
      relParts[d + 1] = byId.folder;
      rel = relParts.join("/");
      folder = byId.folder;
    }}
  }}

  if (CHAR_CATS.has(ci.cat) && relParts.length >= d + 1 && !GROUP_SET.has(relParts[d])) {{
    relParts[d] = grp || "自制NPC";
    rel = relParts.join("/");
  }}

  out.npc_folder = folder;
  out.npc_group = inferNpcGroup(grp, rel, folder);
  out.proposed_rel_path = rel;
  out.updated_at = Number(out.updated_at || 0);
  return out;
}}

// Overrides store: {{ [item_id]: {{ item_id, source_path, archive_origin, original_name, action, category, npc_group, npc_folder, proposed_rel_path }} }}
let overrides = {{}};
try {{
  const saved = localStorage.getItem(STORAGE_KEY);
  if (saved) {{
    const parsed = JSON.parse(saved) || {{}};
    for (const [k, v] of Object.entries(parsed)) {{
      overrides[k] = normalizeLegacyOverride(v);
    }}
  }}
}} catch (e) {{ overrides = {{}}; }}

function saveOverrides() {{
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(overrides)); }} catch (e) {{}}
}}

let ITEMS = [];
let ITEMS_BY_ID = new Map();
let ROOT = null;
let selectedIds = new Set();
let pendingRoleCallback = null;

function esc(s) {{
  return String(s || "").replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
}}

function showToast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
}}

function copyText(txt) {{
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(txt).then(() => showToast("📋 已复制原路径到剪贴板")).catch(() => fallbackCopy(txt));
  }} else {{
    fallbackCopy(txt);
  }}
}}
function fallbackCopy(txt) {{
  const ta = document.createElement("textarea");
  ta.value = txt;
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand("copy"); showToast("📋 已复制原路径到剪贴板"); }} catch (e) {{}}
  document.body.removeChild(ta);
}}

// Recalculate proposed_rel_path cleanly when user changes category/role
function computeNewRelPath(origItem, newCat, npcGroup, npcFolder) {{
  if (newCat === IGNORE_CAT) return `${{IGNORE_BUCKET_NAME}}/${{origItem.original_name}}`;
  const parts = String(origItem.proposed_rel_path || "").split("/").filter(Boolean);
  const leafName = parts[parts.length - 1] || origItem.original_name;

  // Preserve source subfolder / post_id bucket for loose files if present
  let subTrail = [];
  if (origItem.kind === "mod_folder" || origItem.kind === "archive_mod") {{
    subTrail = [leafName];
  }} else {{
    // Extract meaningful inner subfolder(s) after stripping old category (+ old npc group/folder)
    const ci = getCatInfo(parts);
    let startIdx = ci.depth || 1;
    if (CHAR_CATS.has(ci.cat) && parts.length >= ci.depth + 3) startIdx = ci.depth + 2;
    else if (ci.cat === "{Category.DIALOGUE_EVENTS}" && parts.length >= ci.depth + 2) startIdx = ci.depth + 1;
    const tail = parts.slice(startIdx);
    subTrail = tail.length > 0 ? tail : (origItem.post_id ? [`[${{origItem.post_id}}]`, leafName] : [leafName]);
  }}

  if (CHAR_CATS.has(newCat)) {{
    if (npcFolder && npcFolder !== "多人合集" && npcFolder !== "合集与通用") {{
      const grp = npcGroup || "自制NPC";
      return [newCat, grp, npcFolder, ...subTrail].join("/");
    }}
    return [newCat, "多人合集", ...subTrail].join("/");
  }}
  if (newCat === "{Category.DIALOGUE_EVENTS}") {{
    const dir = npcFolder && npcFolder !== "多人合集" ? npcFolder : "合集与通用";
    return [newCat, dir, ...subTrail].join("/");
  }}
  return [newCat, ...subTrail].join("/");
}}

let _lastOvrTs = 0;
function nextOverrideTimestamp() {{
  const now = Date.now();
  _lastOvrTs = now > _lastOvrTs ? now : _lastOvrTs + 1;
  return _lastOvrTs;
}}

function formatOvrTime(ts) {{
  if (!ts || ts <= 0) return "";
  const d = new Date(ts);
  if (isNaN(d.getTime())) return "";
  const pad = n => String(n).padStart(2, "0");
  return `${{pad(d.getHours())}}:${{pad(d.getMinutes())}}:${{pad(d.getSeconds())}}`;
}}

function setItemOverride(rawItem, newCat, npcGroup = "", npcFolder = "", extraMeta = null) {{
  const isIgnore = newCat === IGNORE_CAT;
  const relPath = computeNewRelPath(rawItem, newCat, npcGroup, npcFolder);
  const prev = overrides[rawItem.id] || {{}};
  const entry = {{
    item_id: rawItem.id,
    source_path: rawItem.source_path,
    archive_origin: rawItem.archive_origin || "",
    original_name: rawItem.original_name,
    action: isIgnore ? "ignore" : "override",
    category: newCat,
    npc_group: npcGroup || "",
    npc_folder: npcFolder || "",
    proposed_rel_path: isIgnore ? "" : relPath,
    updated_at: nextOverrideTimestamp(),
  }};
  // Preserve dup_role & duplicate_of so editing category/role on a promoted primary NEVER loses primary status!
  if (prev.dup_role) entry.dup_role = prev.dup_role;
  if (prev.duplicate_of !== undefined) entry.duplicate_of = prev.duplicate_of;
  if (extraMeta && typeof extraMeta === "object") {{
    Object.assign(entry, extraMeta);
  }}
  overrides[rawItem.id] = entry;
}}

function makeNode(name, pathArr) {{
  return {{ name, path: pathArr, subdirs: new Map(), items: [], allItems: [] }};
}}

function rebuildData() {{
  // Resolve user-promoted duplicate primaries per duplicate_group from overrides
  const promotedByGroup = new Map();
  for (const raw of RAW_ITEMS) {{
    if (!raw.duplicate_group) continue;
    const ovr = overrides[raw.id];
    if (ovr && ovr.dup_role === "primary") {{
      promotedByGroup.set(raw.duplicate_group, raw.id);
    }}
  }}

  ITEMS = RAW_ITEMS.map(raw => {{
    const ovr = overrides[raw.id];
    let effDupOf = raw.duplicate_of || "";
    if (raw.duplicate_group && promotedByGroup.has(raw.duplicate_group)) {{
      const chosenId = promotedByGroup.get(raw.duplicate_group);
      effDupOf = raw.id === chosenId ? "" : chosenId;
    }}
    if (!ovr) {{
      const syncedGrp = inferNpcGroup(raw.npc_group, raw.proposed_rel_path, raw.npc_folder);
      return {{ ...raw, duplicate_of: effDupOf, npc_group: syncedGrp, _overridden: false, _ignored: false, _updated_at: 0, _auto_dup_ignore: false }};
    }}
    const isIgn = ovr.action === "ignore" || ovr.category === IGNORE_CAT;
    const effRel = isIgn ? `${{IGNORE_BUCKET_NAME}}/${{raw.original_name}}` : ovr.proposed_rel_path;
    const effFolder = ovr.npc_folder || (isIgn ? "" : raw.npc_folder);
    const effGroup = isIgn ? "" : inferNpcGroup(ovr.npc_group || raw.npc_group, effRel, effFolder);
    return {{
      ...raw,
      duplicate_of: effDupOf,
      category: isIgn ? IGNORE_BUCKET_NAME : ovr.category,
      category_color: CAT_COLOR_MAP[isIgn ? IGNORE_CAT : ovr.category] || "#475569",
      npc_group: effGroup,
      npc_folder: effFolder,
      proposed_rel_path: effRel,
      _overridden: true,
      _ignored: isIgn,
      _updated_at: Number(ovr.updated_at || 0),
      _auto_dup_ignore: Boolean(ovr.auto_dup_ignore),
    }};
  }});

  ITEMS_BY_ID = new Map();
  ROOT = makeNode("全部目录", []);

  for (const it of ITEMS) {{
    ITEMS_BY_ID.set(it.id, it);
    const parts = String(it.proposed_rel_path || "").split("/").filter(Boolean);
    if (parts.length === 0) continue;
    const dirParts = parts.slice(0, -1);
    let node = ROOT;
    node.allItems.push(it);
    for (let i = 0; i < dirParts.length; i++) {{
      const seg = dirParts[i];
      if (!node.subdirs.has(seg)) {{
        node.subdirs.set(seg, makeNode(seg, dirParts.slice(0, i + 1)));
      }}
      node = node.subdirs.get(seg);
      node.allItems.push(it);
    }}
    node.items.push(it);
  }}
}}

let state = {{
  view: "folder",
  preferredFlat: "card",
  folderPath: [],
  catFilter: "ALL",
  q: "",
  unknown: false,
  dup: false,
  ko: false,
  mod: false,
  ovr: false,
  manualOvrOnly: false,
  mojibake: false,
}};

function hasActiveFilter() {{
  return Boolean(
    state.q.trim() || state.unknown || state.dup || state.ko || state.mod || state.ovr || state.mojibake ||
    (state.view !== "folder" && state.catFilter !== "ALL")
  );
}}

function getNode(pathArr) {{
  let cur = ROOT;
  for (const seg of pathArr) {{
    if (!cur.subdirs.has(seg)) return null;
    cur = cur.subdirs.get(seg);
  }}
  return cur;
}}

function collectUniqueThumbs(itemsList, limit = 4) {{
  const out = [];
  const seen = new Set();
  for (const it of itemsList) {{
    if (it.thumb && !seen.has(it.thumb)) {{
      seen.add(it.thumb);
      out.push(it.thumb);
      if (out.length >= limit) break;
    }}
  }}
  return out;
}}

function findFolderZhNote(node) {{
  if (!/[\uac00-\ud7a3]/.test(node.name)) return "";
  for (const it of node.allItems) {{
    if (it.zh_translation && it.ko_source && node.name.includes(it.ko_source.replace(/_\\[\\d+\\]$/, ""))) {{
      return it.zh_translation;
    }}
  }}
  for (const it of node.allItems) {{
    if (it.zh_translation) return it.zh_translation;
  }}
  return "";
}}

function sortSubdirNodes(nodes, parentPath) {{
  return [...nodes].sort((a, b) => {{
    if (parentPath.length === 0) {{
      if (a.name === IGNORE_BUCKET_NAME) return 1;
      if (b.name === IGNORE_BUCKET_NAME) return -1;
      const ia = TOP_GROUPS.indexOf(a.name);
      const ib = TOP_GROUPS.indexOf(b.name);
      return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
    }}
    if (parentPath.length === 1 && (parentPath[0] === "03_美化外观" || parentPath[0] === "04_新增内容与玩法")) {{
      const ia = CAT_ORDER.indexOf(parentPath[0] + "/" + a.name);
      const ib = CAT_ORDER.indexOf(parentPath[0] + "/" + b.name);
      return (ia === -1 ? 999 : ia) - (ib === -1 ? 999 : ib);
    }}
    const parentJoined = parentPath.join("/");
    if (parentJoined === "{Category.DIALOGUE_EVENTS}") {{
      if (a.name === "合集与通用") return 1;
      if (b.name === "合集与通用") return -1;
      return a.name.toLowerCase().localeCompare(b.name.toLowerCase(), "en", {{ numeric: true }});
    }}
    if (parentPath.length === 3 && CHAR_CATS.has(parentPath[0] + "/" + parentPath[1])) {{
      return a.name.toLowerCase().localeCompare(b.name.toLowerCase(), "en", {{ numeric: true }});
    }}
    return a.name.toLowerCase().localeCompare(b.name.toLowerCase(), "zh-CN", {{ numeric: true }});
  }});
}}

function categoryOptionsHtml(selectedVal, placeholderLabel = "") {{
  let html = placeholderLabel ? `<option value="">${{esc(placeholderLabel)}}</option>` : "";
  const grouped = new Map();
  for (const c of CAT_ORDER) {{
    if (c.includes("/")) {{
      const [top, sub] = c.split("/");
      if (!grouped.has(top)) grouped.set(top, []);
      grouped.get(top).push({{ val: c, label: sub }});
    }} else {{
      if (!grouped.has("__TOP__" + c)) grouped.set("__TOP__" + c, [{{ val: c, label: c }}]);
    }}
  }}
  for (const [k, list] of grouped.entries()) {{
    if (k.startsWith("__TOP__")) {{
      const it = list[0];
      html += `<option value="${{esc(it.val)}}" ${{selectedVal === it.val ? "selected" : ""}}>${{esc(it.label)}}</option>`;
    }} else {{
      html += `<optgroup label="${{esc(k)}}">`;
      for (const it of list) {{
        html += `<option value="${{esc(it.val)}}" ${{selectedVal === it.val ? "selected" : ""}}>${{esc(it.label)}}</option>`;
      }}
      html += `</optgroup>`;
    }}
  }}
  html += `<option value="${{IGNORE_CAT}}" ${{selectedVal === IGNORE_CAT ? "selected" : ""}}>🚫 忽略 / 不复制</option>`;
  return html;
}}

// Role Picker Modal Logic
function openRoleModal(titleText, onPick, prefillOpts = {{}}) {{
  pendingRoleCallback = onPick;
  rolePickerGroupFilter = "ALL";
  document.getElementById("roleModalTitle").textContent = titleText;
  document.getElementById("roleSearch").value = "";
  const prefillName = prefillOpts.name || "";
  const prefillGroup = prefillOpts.group || "自制NPC";
  document.getElementById("customNpcInput").value = prefillName;
  const grpSel = document.getElementById("customNpcGroup");
  const validGroups = [...grpSel.options].map(o => o.value);
  grpSel.value = validGroups.includes(prefillGroup) ? prefillGroup : "自制NPC";
  renderRoleGroupPills();
  renderRoleOptions();
  document.getElementById("roleModal").classList.add("open");
  setTimeout(() => document.getElementById("roleSearch").focus(), 50);
}}

function setRoleGroupFilter(grp) {{
  rolePickerGroupFilter = grp;
  renderRoleGroupPills();
  renderRoleOptions();
}}

function renderRoleGroupPills() {{
  const box = document.getElementById("roleGroupPills");
  let html = `<button class="pill ${{rolePickerGroupFilter==='ALL'?'active':''}}" onclick="setRoleGroupFilter('ALL')">全部 (${{NPC_LIST.length}})</button>`;
  for (const g of ROLE_PICKER_GROUPS) {{
    const cnt = NPC_LIST.filter(n => n.group === g).length;
    html += `<button class="pill ${{rolePickerGroupFilter===g?'active':''}}" onclick="setRoleGroupFilter('${{esc(g)}}')">${{esc(g)}} (${{cnt}})</button>`;
  }}
  box.innerHTML = html;
}}

function closeRoleModal() {{
  pendingRoleCallback = null;
  document.getElementById("roleModal").classList.remove("open");
  render();
}}

function renderRoleOptions() {{
  const q = document.getElementById("roleSearch").value.trim().toLowerCase();
  let list = NPC_LIST;
  if (rolePickerGroupFilter !== "ALL") {{
    list = list.filter(n => n.group === rolePickerGroupFilter);
  }}
  if (q) {{
    list = list.filter(n => n.search.includes(q));
  }}
  const box = document.getElementById("roleList");
  if (list.length === 0) {{
    const hint = "未在词典中找到，可在下方直接修改/手填角色名并选择对应模组分组";
    box.innerHTML = `<div style="padding:14px;text-align:center;color:#888;font-size:12.5px;">${{hint}}</div>`;
    return;
  }}

  // Group by mod group and sort strictly A-Z (case-insensitive) inside each group!
  const byGroup = new Map();
  for (const n of list) {{
    if (!byGroup.has(n.group)) byGroup.set(n.group, []);
    byGroup.get(n.group).push(n);
  }}
  let html = "";
  for (const g of GROUP_ORDER) {{
    const arr = byGroup.get(g);
    if (!arr || arr.length === 0) continue;
    arr.sort((a, b) => a.id.toLowerCase().localeCompare(b.id.toLowerCase(), "en"));
    html += `<div class="role-grp-hdr">🏷️ ${{esc(g)}}（${{arr.length}}）</div>`;
    html += arr.map(n => `
      <div class="role-opt" onclick="pickRole('${{esc(n.group)}}', '${{esc(n.folder)}}')">
        <strong>${{esc(n.folder)}}</strong>
        <span class="badge b-npc">${{esc(n.group)}}</span>
      </div>
    `).join("");
  }}
  box.innerHTML = html;
}}

function pickRole(group, folder) {{
  const cb = pendingRoleCallback;
  pendingRoleCallback = null;
  document.getElementById("roleModal").classList.remove("open");
  if (cb) cb(group, folder);
}}

function confirmCustomRole() {{
  const val = document.getElementById("customNpcInput").value.trim();
  const grp = document.getElementById("customNpcGroup").value || "自制NPC";
  if (!val) {{ showToast("请输入角色名"); return; }}
  pickRole(grp, val);
}}

function confirmSharedRole() {{
  pickRole("多人合集", "合集与通用");
}}

// Single item category change
function onItemCatChange(itemId, newCat) {{
  const raw = RAW_ITEMS.find(x => x.id === itemId);
  const eff = ITEMS_BY_ID.get(itemId) || raw;
  if (!raw || !newCat) return;
  if (ROLE_CATS.has(newCat)) {{
    const preName = eff.npc_folder || cleanNameForRoleInput(raw.original_name);
    const preGrp = eff.npc_group || "自制NPC";
    openRoleModal(`为「${{raw.display_name}}」选择归属角色（${{newCat}}）`, (grp, fld) => {{
      setItemOverride(raw, newCat, grp, fld);
      saveOverrides();
      render();
      showToast(`已将条目修正到 ${{newCat}} / ${{grp}} / ${{fld}}`);
    }}, {{ name: preName, group: preGrp }});
  }} else {{
    setItemOverride(raw, newCat);
    saveOverrides();
    render();
    showToast(newCat === IGNORE_CAT ? "已标记为忽略/不复制" : `已修正分类为 ${{newCat}}`);
  }}
}}

// Direct role/group edit while keeping current category unchanged
function openItemRolePicker(itemId) {{
  const raw = RAW_ITEMS.find(x => x.id === itemId);
  const eff = ITEMS_BY_ID.get(itemId) || raw;
  if (!raw || !eff || eff._ignored) return;
  const curCat = eff.category;
  if (!ROLE_CATS.has(curCat)) return;
  const preName = eff.npc_folder || cleanNameForRoleInput(raw.original_name);
  const preGrp = eff.npc_group || "自制NPC";
  openRoleModal(`为「${{raw.display_name}}」修改归属角色（${{curCat}}）`, (grp, fld) => {{
    setItemOverride(raw, curCat, grp, fld);
    saveOverrides();
    render();
    showToast(`已将条目修正到 ${{curCat}} / ${{grp}} / ${{fld}}`);
  }}, {{ name: preName, group: preGrp }});
}}

function _cleanupDupGroupOnUndo(itemId) {{
  const ovr = overrides[itemId];
  const raw = RAW_ITEMS.find(r => r.id === itemId);
  const gid = raw ? raw.duplicate_group : "";
  const wasDupRole = ovr && (ovr.dup_role === "primary" || ovr.dup_role === "duplicate");
  delete overrides[itemId];

  if (gid && wasDupRole) {{
    // Restore any auto-demoted/auto-ignored companions in the same duplicate group so the group is never left without a primary
    const groupMembers = RAW_ITEMS.filter(r => r.duplicate_group === gid && r.id !== itemId);
    for (const m of groupMembers) {{
      const mo = overrides[m.id];
      if (!mo) continue;
      if (ovr.dup_role === "primary") {{
        // Undoing promoted primary: restore auto-demoted old primary & clear stale duplicate_of pointers
        if (mo.auto_dup_demote) {{
          delete overrides[m.id];
        }} else if (mo.duplicate_of === itemId) {{
          mo.duplicate_of = m.duplicate_of || "";
        }}
      }} else if (ovr.dup_role === "duplicate") {{
        // Undoing demoted old primary: clear promoted primary's dup_role if old primary was originally the default primary
        if (!raw.duplicate_of && mo.dup_role === "primary") {{
          delete mo.dup_role;
          delete mo.duplicate_of;
        }}
      }}
    }}
  }}
}}

function undoItemOverride(itemId) {{
  _cleanupDupGroupOnUndo(itemId);
  saveOverrides();
  render();
  showToast("已撤销该条人工修正");
}}

function countAutoDupIgnores() {{
  let cnt = 0;
  for (const v of Object.values(overrides)) {{
    if (v && v.auto_dup_ignore) cnt++;
  }}
  return cnt;
}}

function onClickIgnoreDupsBtn() {{
  if (countAutoDupIgnores() > 0) {{
    undoAutoIgnoreDuplicates();
  }} else {{
    ignoreAllDuplicateCopies();
  }}
}}

// One-click ignore all duplicate copies (keeps every group's primary intact, tagged auto_dup_ignore: true)
function ignoreAllDuplicateCopies() {{
  const dupCopies = ITEMS.filter(it => it.duplicate_of && !it._ignored);
  if (dupCopies.length === 0) {{
    showToast("当前没有待忽略的重复副本（或已全部忽略）");
    return;
  }}
  for (const it of dupCopies) {{
    const raw = RAW_ITEMS.find(r => r.id === it.id);
    if (!raw) continue;
    setItemOverride(raw, IGNORE_CAT, "", "", {{
      dup_role: "duplicate",
      duplicate_of: it.duplicate_of,
      auto_dup_ignore: true,
    }});
  }}
  saveOverrides();
  render();
  showToast(`♻️ 已一键忽略 ${{dupCopies.length}} 个重复副本（已保留所有主本，可随时一键撤销）`);
}}

// Undo ONLY entries created by one-click ignore duplicates (NEVER touches user's manual edits!)
function undoAutoIgnoreDuplicates() {{
  let removed = 0;
  for (const [k, v] of Object.entries(overrides)) {{
    if (v && v.auto_dup_ignore) {{
      delete overrides[k];
      removed++;
    }}
  }}
  if (removed === 0) {{
    showToast("当前没有可取消的一键忽略重复记录");
    return;
  }}
  saveOverrides();
  render();
  showToast(`↩️ 已取消忽略 ${{removed}} 个重复副本（保留了全部手动分类修正）`);
}}

// Promote a duplicate copy to become the group's primary, demoting the old primary
function promoteDuplicatePrimary(newPrimaryId) {{
  const targetEff = ITEMS_BY_ID.get(newPrimaryId);
  const targetRaw = RAW_ITEMS.find(r => r.id === newPrimaryId);
  if (!targetEff || !targetRaw || !targetEff.duplicate_group) return;

  const gid = targetEff.duplicate_group;
  const groupItems = ITEMS.filter(it => it.duplicate_group === gid);
  const oldPrimary = groupItems.find(it => !it.duplicate_of && it.id !== newPrimaryId);
  const anyIgnoredInGroup = groupItems.some(it => it._ignored);

  // 1. Promote targetRaw to primary (un-ignore if it was ignored, clear auto_dup_ignore)
  const keepCat = targetEff._ignored ? targetRaw.category : targetEff.category;
  const keepGrp = targetEff._ignored ? targetRaw.npc_group : targetEff.npc_group;
  const keepFld = targetEff._ignored ? targetRaw.npc_folder : targetEff.npc_folder;
  setItemOverride(targetRaw, keepCat, keepGrp, keepFld, {{
    dup_role: "primary",
    duplicate_of: "",
    auto_dup_ignore: false,
    auto_dup_demote: false,
  }});

  // 2. Demote old primary (and auto-ignore if ignore-dups is active in this group)
  if (oldPrimary) {{
    const oldRaw = RAW_ITEMS.find(r => r.id === oldPrimary.id);
    if (oldRaw) {{
      if (anyIgnoredInGroup) {{
        setItemOverride(oldRaw, IGNORE_CAT, "", "", {{
          dup_role: "duplicate",
          duplicate_of: newPrimaryId,
          auto_dup_demote: true,
        }});
      }} else {{
        setItemOverride(oldRaw, oldPrimary.category, oldPrimary.npc_group, oldPrimary.npc_folder, {{
          dup_role: "duplicate",
          duplicate_of: newPrimaryId,
          auto_dup_demote: true,
        }});
      }}
    }}
  }}

  // 3. Update any other members' duplicate_of pointer if they already have overrides
  for (const m of groupItems) {{
    if (m.id === newPrimaryId || (oldPrimary && m.id === oldPrimary.id)) continue;
    if (overrides[m.id]) {{
      overrides[m.id].dup_role = "duplicate";
      overrides[m.id].duplicate_of = newPrimaryId;
    }}
  }}

  saveOverrides();
  render();
  showToast(`⭐ 已将「${{targetRaw.display_name}}」设为主本${{anyIgnoredInGroup ? "，并自动忽略原主本" : ""}}`);
}}

const GROUPED_TOP_CATS = new Set(["03_美化外观", "04_新增内容与玩法"]);
const FIXED_SYSTEM_SUBBUCKETS = new Set([
  "03_美化外观/03_农夫体型与宝宝/农夫体型",
  "03_美化外观/03_农夫体型与宝宝/宝宝行走图",
  "03_美化外观/11_物品图标与鱼类/鱼类",
  "04_新增内容与玩法/03_对话与剧情扩展/合集与通用",
]);

function canQuickMoveFolder(pathArr) {{
  const p = Array.isArray(pathArr) ? pathArr : [];
  if (p.length <= 1) return false;
  if (p.length === 2 && (CAT_SET.has(p[0] + "/" + p[1]) || GROUPED_TOP_CATS.has(p[0]))) return false;
  if (p.length === 3 && CHAR_CATS.has(p[0] + "/" + p[1]) && GROUP_SET.has(p[2])) return false;
  if (p.length === 3 && FIXED_SYSTEM_SUBBUCKETS.has(p.join("/"))) return false;
  return true;
}}

// Whole folder category change
function onFolderCatChange(pathJson, newCat) {{
  if (!newCat) return;
  const pathArr = JSON.parse(pathJson);
  if (!canQuickMoveFolder(pathArr)) return;
  const node = getNode(pathArr);
  if (!node || node.allItems.length === 0) return;
  const targetRawItems = node.allItems.map(it => RAW_ITEMS.find(r => r.id === it.id)).filter(Boolean);

  const applyAll = (grp = "", fld = "") => {{
    for (const raw of targetRawItems) {{
      setItemOverride(raw, newCat, grp, fld);
    }}
    saveOverrides();
    render();
    showToast(`已将文件夹「${{node.name}}」下全部 ${{targetRawItems.length}} 条修正为 ${{newCat === IGNORE_CAT ? "忽略/不复制" : newCat}}`);
  }};

  if (ROLE_CATS.has(newCat)) {{
    const preName = cleanNameForRoleInput(node.name);
    const grps = new Set(node.allItems.map(x => x.npc_group).filter(Boolean));
    const preGrp = grps.size === 1 ? [...grps][0] : "自制NPC";
    openRoleModal(`整文件夹「${{node.name}}」（共 ${{targetRawItems.length}} 条）归属角色`, (grp, fld) => applyAll(grp, fld), {{ name: preName, group: preGrp }});
  }} else {{
    applyAll();
  }}
}}

// Batch Selection & Actions
function toggleSelect(itemId, checked) {{
  if (checked) selectedIds.add(itemId);
  else selectedIds.delete(itemId);
  updateBatchBar();
}}

function selectAllVisible() {{
  const list = filterFlatItems();
  for (const it of list) selectedIds.add(it.id);
  render();
}}

function clearSelection() {{
  selectedIds.clear();
  render();
}}

function updateBatchBar() {{
  const bar = document.getElementById("batchBar");
  document.getElementById("batchCount").textContent = `已勾选 ${{selectedIds.size}} 项`;
  bar.classList.toggle("open", selectedIds.size > 0);
}}

function applyBatchCategory() {{
  const newCat = document.getElementById("batchCatSelect").value;
  if (!newCat || selectedIds.size === 0) return;
  const rawList = [...selectedIds].map(id => RAW_ITEMS.find(r => r.id === id)).filter(Boolean);
  const doApply = (grp = "", fld = "") => {{
    for (const raw of rawList) setItemOverride(raw, newCat, grp, fld);
    saveOverrides();
    selectedIds.clear();
    render();
    showToast(`已批量修正 ${{rawList.length}} 条`);
  }};
  if (ROLE_CATS.has(newCat)) {{
    const firstRaw = rawList[0];
    const firstEff = ITEMS_BY_ID.get(firstRaw.id) || firstRaw;
    const preName = firstEff.npc_folder || cleanNameForRoleInput(firstRaw.original_name);
    const preGrp = firstEff.npc_group || "自制NPC";
    openRoleModal(`为选中的 ${{rawList.length}} 条选择归属角色（${{newCat}}）`, (grp, fld) => doApply(grp, fld), {{ name: preName, group: preGrp }});
  }} else {{
    doApply();
  }}
}}

function applyBatchIgnore() {{
  if (selectedIds.size === 0) return;
  const rawList = [...selectedIds].map(id => RAW_ITEMS.find(r => r.id === id)).filter(Boolean);
  for (const raw of rawList) setItemOverride(raw, IGNORE_CAT);
  saveOverrides();
  selectedIds.clear();
  render();
  showToast(`已批量将 ${{rawList.length}} 条设为忽略/不复制`);
}}

function applyBatchUndo() {{
  if (selectedIds.size === 0) return;
  for (const id of selectedIds) _cleanupDupGroupOnUndo(id);
  saveOverrides();
  selectedIds.clear();
  render();
  showToast("已批量撤销人工修正");
}}

// Import / Export overrides.json
function exportOverrides() {{
  const count = Object.keys(overrides).length;
  const payload = {{
    schema_version: "1.0",
    exported_at: new Date().toISOString(),
    report_sources: REPORT_SOURCES,
    override_count: count,
    overrides: overrides,
  }};
  const blob = new Blob([JSON.stringify(payload, null, 2)], {{ type: "application/json;charset=utf-8" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "overrides.json";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
  showToast(`💾 已导出 overrides.json（共 ${{count}} 条人工修正）`);
}}

function importOverrides(event) {{
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {{
    try {{
      const data = JSON.parse(reader.result);
      const incoming = data.overrides || data;
      if (!incoming || typeof incoming !== "object") throw new Error("格式无效");
      let merged = 0;
      const rawById = new Map(RAW_ITEMS.map(r => [r.id, r]));
      const rawByKey = new Map(RAW_ITEMS.map(r => [`${{String(r.source_path||"").toLowerCase()}}||${{r.archive_origin||""}}||${{r.original_name||""}}`, r]));
      for (const [k, v] of Object.entries(incoming)) {{
        if (!v || typeof v !== "object" || (v.action !== "override" && v.action !== "ignore")) continue;
        let targetId = k;
        const direct = rawById.get(k);
        const bySrcKey = `${{String(v.source_path||"").toLowerCase()}}||${{v.archive_origin||""}}||${{v.original_name||""}}`;
        if (!direct || (v.source_path && direct.source_path.toLowerCase() !== String(v.source_path).toLowerCase())) {{
          const matched = rawByKey.get(bySrcKey);
          if (matched) targetId = matched.id;
        }}
        const normalized = normalizeLegacyOverride({{ ...v, item_id: targetId }});
        overrides[targetId] = normalized;
        merged++;
      }}
      saveOverrides();
      render();
      showToast(`📂 已导入并应用 ${{merged}} 条修正记录`);
    }} catch (err) {{
      alert("导入 overrides.json 失败：" + err.message);
    }}
  }};
  reader.readAsText(file, "utf-8");
  event.target.value = "";
}}

function clearAllOverrides() {{
  const count = Object.keys(overrides).length;
  if (count === 0) {{ showToast("当前没有人工修正记录"); return; }}
  if (!confirm(`确定要清空全部 ${{count}} 条人工修正记录并恢复原始识别结果吗？`)) return;
  overrides = {{}};
  saveOverrides();
  render();
  showToast("已清空全部人工修正");
}}

// Navigation & View actions
function openFolder(pathArr) {{
  state.folderPath = [...pathArr];
  state.view = "folder";
  state.q = "";
  state.unknown = false; state.dup = false; state.ko = false; state.mod = false; state.ovr = false; state.mojibake = false;
  state.catFilter = "ALL";
  document.getElementById("searchBox").value = "";
  render();
  window.scrollTo({{ top: 0, behavior: "smooth" }});
}}

function goUp() {{
  if (state.folderPath.length === 0) return;
  if (state.folderPath.length === 4 && CHAR_CATS.has(state.folderPath[0] + "/" + state.folderPath[1])) {{
    state.folderPath = [state.folderPath[0], state.folderPath[1]];
  }} else {{
    state.folderPath = state.folderPath.slice(0, -1);
  }}
  render();
}}

function setView(v) {{
  state.view = v;
  if (v === "card" || v === "table") state.preferredFlat = v;
  if (v === "folder" && hasActiveFilter()) {{
    resetToFolderRoot();
    return;
  }}
  render();
}}

function resetToFolderRoot() {{
  state.view = "folder";
  state.folderPath = [];
  state.catFilter = "ALL";
  state.q = "";
  state.unknown = false; state.dup = false; state.ko = false; state.mod = false; state.ovr = false; state.mojibake = false;
  document.getElementById("searchBox").value = "";
  render();
}}

function clickCatPill(catName) {{
  if (state.view === "folder" && !hasActiveFilter()) {{
    state.folderPath = catName === "ALL" ? [] : catName.split("/");
    render();
  }} else {{
    state.catFilter = catName;
    render();
  }}
}}

function toggleFlag(k) {{
  state[k] = !state[k];
  state.mojibake = false;
  if (hasActiveFilter()) {{
    if (state.view === "folder") state.view = state.preferredFlat;
  }} else {{
    state.view = "folder";
  }}
  render();
}}

function quickFilter(mode) {{
  state.q = "";
  document.getElementById("searchBox").value = "";
  state.unknown = false; state.dup = false; state.ko = false; state.mod = false; state.ovr = false; state.mojibake = false;
  state.catFilter = "ALL";
  if (mode === "review") state.catFilter = "{Category.NEEDS_REVIEW}";
  if (mode === "unknown") state.unknown = true;
  if (mode === "dup") state.dup = true;
  if (mode === "mojibake") state.mojibake = true;
  if (mode === "ovr") state.ovr = true;
  state.view = state.preferredFlat;
  render();
}}

function openModalById(id) {{
  const it = ITEMS_BY_ID.get(id);
  if (!it || (!it.full_img && !it.thumb)) return;
  document.getElementById("modalTitle").textContent = `${{it.display_name}} ${{it.image_size ? '(' + it.image_size + ')' : ''}}`;
  document.getElementById("modalImg").src = it.full_img || it.thumb;
  document.getElementById("modalFoot").innerHTML =
    `<div><strong>归类去向：</strong>${{esc(it.proposed_rel_path)}}</div>` +
    `<div><strong>来源路径：</strong>${{esc(it.source_path)}} ${{it.archive_origin ? '（压缩包：' + esc(it.archive_origin) + '）' : ''}}</div>` +
    (it.zh_translation ? `<div><strong>韩文备注：</strong>${{esc(it.zh_translation)}}</div>` : "");
  document.getElementById("modal").classList.add("open");
}}
function closeModal() {{ document.getElementById("modal").classList.remove("open"); }}
document.addEventListener("keydown", e => {{
  if (e.key === "Escape") {{ closeModal(); closeRoleModal(); }}
}});

function filterFlatItems() {{
  const q = state.q.trim().toLowerCase();
  const filtered = ITEMS.filter(it => {{
    if (state.catFilter !== "ALL") {{
      if (it.category !== state.catFilter && !it.category.startsWith(state.catFilter + "/")) return false;
    }}
    if (state.unknown && !it.from_unknown_number) return false;
    if (state.dup && !it.duplicate_group) return false;
    if (state.ko && !it.zh_translation) return false;
    if (state.mod && !(it.kind === "mod_folder" || it.kind === "archive_mod")) return false;
    if (state.ovr && !it._overridden) return false;
    if (state.ovr && state.manualOvrOnly && it._auto_dup_ignore) return false;
    if (state.mojibake && !it.mojibake_from) return false;
    if (q) {{
      const hay = [
        it.display_name, it.original_name, it.category, it.reason,
        it.proposed_rel_path, it.source_path, it.npc_folder, it.post_id,
        it.zh_translation, it.ko_source, it.manifest_name, it.archive_origin
      ].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});
  if (state.dup) {{
    filtered.sort((a, b) => {{
      const ga = a.duplicate_group || "";
      const gb = b.duplicate_group || "";
      if (ga !== gb) return ga.localeCompare(gb);
      const pa = a.duplicate_of ? 1 : 0;
      const pb = b.duplicate_of ? 1 : 0;
      if (pa !== pb) return pa - pb;
      return String(a.display_name || "").localeCompare(String(b.display_name || ""), "zh-CN");
    }});
  }} else if (state.ovr) {{
    // Sort overridden items newest-first by updated_at (legacy entries with 0 fall to the bottom)
    filtered.sort((a, b) => (b._updated_at || 0) - (a._updated_at || 0));
  }}
  return filtered;
}}

function renderBadges(it) {{
  let b = "";
  if (it._ignored) {{
    b += `<span class="badge b-ign">🚫 已忽略/不复制</span>`;
  }} else {{
    b += `<span class="badge b-cat" style="background:${{it.category_color}}">${{esc(it.category)}}</span>`;
  }}
  if (it._overridden) {{
    const tStr = formatOvrTime(it._updated_at);
    b += `<span class="badge b-ovr">✏️ 已人工修正${{tStr ? ' ' + tStr : ''}}</span>`;
  }}
  if (it.npc_folder && !it._ignored) {{
    if (ROLE_CATS.has(it.category)) {{
      b += `<span class="badge b-npc clickable" onclick="openItemRolePicker('${{esc(it.id)}}')" title="点击修改归属角色">${{esc(it.npc_group)}} · ${{esc(it.npc_folder)}}</span>`;
    }} else {{
      b += `<span class="badge b-npc">${{esc(it.npc_group)}} · ${{esc(it.npc_folder)}}</span>`;
    }}
  }}
  if (it.framework) b += `<span class="badge b-fw">${{esc(it.framework)}}${{it.file_count > 1 ? ' ('+it.file_count+'文件)' : ''}}</span>`;
  if (it.post_id) b += `<span class="badge b-post">🎁 编号 ${{esc(it.post_id)}}</span>`;
  if (it.duplicate_of) b += `<span class="badge b-dup">♻️ 重复副本 (#${{esc(it.duplicate_group)}})</span>`;
  else if (it.duplicate_group) b += `<span class="badge b-dup">♻️ 主本 (#${{esc(it.duplicate_group)}})</span>`;
  if (it.mojibake_from) b += `<span class="badge b-fix">🔧 已还原乱码</span>`;
  if (!it._overridden) {{
    const confLabel = it.confidence === "high" ? "高置信" : (it.confidence === "medium" ? "中置信" : "需确认");
    b += `<span class="badge b-conf-${{it.confidence}}">${{confLabel}}</span>`;
  }}
  return b;
}}

function renderItemCard(it, showCheckbox = false) {{
  const isRev = it.category === "{Category.NEEDS_REVIEW}";
  const thumbHtml = it.thumb
    ? `<img src="${{esc(it.thumb)}}" loading="lazy" alt="thumb" />`
    : `<div class="thumb-placeholder">${{it.framework === 'JSON' || it.category === '{Category.DIALOGUE_EVENTS}' ? '💬' : '📁'}}<span>${{esc(it.framework || 'FILE')}}</span></div>`;
  const zhHtml = it.zh_translation
    ? `<div class="zh-note">🇰🇷 中文备注：<strong>${{esc(it.zh_translation)}}</strong>${{it.mojibake_from ? ' <span style="opacity:.7">（原乱码：' + esc(it.mojibake_from) + '）</span>' : ''}}</div>`
    : (it.mojibake_from ? `<div class="zh-note">🔧 已从乱码 <code>${{esc(it.mojibake_from)}}</code> 自动还原</div>` : "");
  const curSelVal = it._ignored ? IGNORE_CAT : it.category;
  const chkHtml = showCheckbox
    ? `<input type="checkbox" class="item-chk" ${{selectedIds.has(it.id) ? "checked" : ""}} onchange="toggleSelect('${{esc(it.id)}}', this.checked)" />`
    : "";
  return `
    <div class="card ${{isRev ? 'is-review' : ''}} ${{it.duplicate_group ? 'is-dup' : ''}} ${{it._overridden ? 'is-overridden' : ''}} ${{it._ignored ? 'is-ignored' : ''}}">
      <div class="card-top">
        <div class="thumb-box" onclick="openModalById('${{esc(it.id)}}')" title="点击查看大图">${{thumbHtml}}</div>
        <div class="card-info">
          <div class="card-head-row">${{chkHtml}}<div class="card-title">${{esc(it.display_name)}}</div></div>
          <div class="badges">${{renderBadges(it)}}</div>
          ${{zhHtml}}
          <div class="reason">${{esc(it.reason)}} ${{it.image_size ? '｜ ' + esc(it.image_size) : ''}} ｜ ${{esc(it.size_str)}}</div>
        </div>
      </div>
      <div class="card-controls">
        <select onchange="onItemCatChange('${{esc(it.id)}}', this.value)" title="修改此条目分类">
          ${{categoryOptionsHtml(curSelVal)}}
        </select>
        ${{!it._ignored && ROLE_CATS.has(it.category) ? `<button class="mini-btn role-btn" onclick="openItemRolePicker('${{esc(it.id)}}')" title="保持当前大类，直接修改归属角色与模组分组">👤 改角色</button>` : ""}}
        ${{it.duplicate_of ? `<button class="mini-btn keep-btn" onclick="promoteDuplicatePrimary('${{esc(it.id)}}')" title="改留这份作为主本，并将原主本切换为重复副本">⭐ 改留这份（设为主本）</button>` : ""}}
        ${{it._overridden ? `<button class="mini-btn undo" onclick="undoItemOverride('${{esc(it.id)}}')">↩️ 撤销</button>` : ""}}
        <button class="mini-btn" onclick="copyText(this.dataset.src)" data-src="${{esc(it.source_path)}}">📋 复制原路径</button>
      </div>
      <div class="card-paths">
        <div class="path-line dest-path"><strong>去向：</strong>${{it._ignored ? '🚫 已标记忽略（执行复制时跳过）' : esc(it.proposed_rel_path)}}</div>
        <div class="path-line src-path"><strong>来源：</strong>${{esc(it.source_path)}}${{it.archive_origin ? ' 〔压缩包：' + esc(it.archive_origin) + '〕' : ''}}</div>
      </div>
    </div>`;
}}

function renderFolderCard(node, opts = {{}}) {{
  const joinedCat = node.path.length >= 2 && CAT_SET.has(node.path[0] + "/" + node.path[1])
    ? (node.path[0] + "/" + node.path[1])
    : (node.path[0] || "");
  const color = CAT_COLOR_MAP[joinedCat === IGNORE_BUCKET_NAME ? IGNORE_CAT : joinedCat] || "#3b7a57";
  const thumbs = collectUniqueThumbs(node.allItems, 4);
  let previewHtml = "";
  if (thumbs.length > 0) {{
    const cells = thumbs.map(t => `<div class="cell"><img src="${{esc(t)}}" loading="lazy" alt="preview" /></div>`).join("");
    previewHtml = `<div class="folder-preview cnt-${{thumbs.length}}">${{cells}}</div>`;
  }} else {{
    const icon = joinedCat === "{Category.DIALOGUE_EVENTS}" ? "💬" : (joinedCat.startsWith("98_") ? "🗄️" : (joinedCat === IGNORE_BUCKET_NAME ? "🚫" : "📁"));
    previewHtml = `<div class="folder-preview cnt-1"><div class="folder-empty-icon">${{icon}}<span>纯文本 / 配置目录</span></div></div>`;
  }}

  const totalCount = node.allItems.length;
  const subCount = node.subdirs.size;
  const dupCount = node.allItems.filter(x => x.duplicate_of).length;
  const unkCount = node.allItems.filter(x => x.from_unknown_number).length;
  const modCount = node.allItems.filter(x => x.kind === "mod_folder" || x.kind === "archive_mod").length;
  const ovrCount = node.allItems.filter(x => x._overridden).length;

  let statsText = "";
  if (opts.isCharRoot) {{
    let charCnt = 0;
    for (const grp of node.subdirs.values()) charCnt += grp.subdirs.size;
    statsText = `${{charCnt}} 位角色 · ${{totalCount}} 个条目`;
  }} else if (opts.isCharCard) {{
    const sets = subCount + node.items.length;
    statsText = `${{sets}} 套美化 · ${{totalCount}} 个文件`;
  }} else if (subCount > 0) {{
    statsText = `${{subCount}} 个子文件夹 · ${{totalCount}} 个条目`;
  }} else {{
    statsText = `${{totalCount}} 个条目`;
  }}

  const zhNote = findFolderZhNote(node);
  let badgeGroup = opts.groupLabel || "";
  if (!badgeGroup && node.path.length >= 3 && CHAR_CATS.has(node.path[0] + "/" + node.path[1]) && GROUP_SET.has(node.path[2])) {{
    badgeGroup = node.path[2];
  }}
  if (!badgeGroup) {{
    const dictHit = NPC_BY_FOLDER.get(node.name.toLowerCase()) || NPC_BY_ID.get(node.name.split("_")[0].toLowerCase());
    if (dictHit && dictHit.group) badgeGroup = dictHit.group;
  }}
  if (!badgeGroup) {{
    const grps = new Set(node.allItems.map(x => x.npc_group).filter(Boolean));
    if (grps.size === 1) badgeGroup = [...grps][0];
  }}
  let miniBadges = "";
  if (badgeGroup) miniBadges += `<span class="badge b-npc">${{esc(badgeGroup)}}</span>`;
  if (ovrCount > 0) miniBadges += `<span class="badge b-ovr">✏️ ${{ovrCount}} 已修</span>`;
  if (modCount > 0) miniBadges += `<span class="badge b-fw">📦 ${{modCount}} Mod</span>`;
  if (unkCount > 0) miniBadges += `<span class="badge b-post">🎁 ${{unkCount}} 盲盒</span>`;
  if (dupCount > 0) miniBadges += `<span class="badge b-dup">♻️ ${{dupCount}} 重复</span>`;

  const pathJson = esc(JSON.stringify(node.path));
  const showQuickMove = !opts.isCharRoot && canQuickMoveFolder(node.path);
  const quickMoveHtml = showQuickMove ? `
    <div class="folder-action" onclick="event.stopPropagation()">
      <select onchange="onFolderCatChange(this.dataset.path, this.value); this.value='';" data-path="${{pathJson}}">
        ${{categoryOptionsHtml("", "⚡ 整文件夹改分类...")}}
      </select>
    </div>` : "";

  return `
    <div class="folder-card" onclick="openFolder(JSON.parse(this.dataset.path))" data-path="${{pathJson}}">
      <div class="folder-strip" style="background:${{color}}"></div>
      ${{previewHtml}}
      <div class="folder-body">
        <div class="folder-name"><span>📁</span><span>${{esc(node.name)}}</span></div>
        ${{zhNote ? `<div class="folder-zh">🇰🇷 ${{esc(zhNote)}}</div>` : ""}}
        <div class="folder-stats">${{statsText}}</div>
        ${{miniBadges ? `<div class="folder-mini-badges">${{miniBadges}}</div>` : ""}}
      </div>
      ${{quickMoveHtml}}
    </div>`;
}}

function renderKpis() {{
  const reviewCnt = ITEMS.filter(x => x.category === "{Category.NEEDS_REVIEW}").length;
  const unkCnt = ITEMS.filter(x => x.from_unknown_number).length;
  const dupCnt = ITEMS.filter(x => x.duplicate_of).length;
  const ovrCnt = Object.keys(overrides).length;
  const mojCnt = ITEMS.filter(x => x.mojibake_from).length;

  document.getElementById("btnExportOvr").textContent = `💾 导出人工修正清单 (${{ovrCnt}})`;
  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi green" onclick="resetToFolderRoot()"><div class="num">${{ITEMS.length}}</div><div class="lbl">📁 总条目（回根目录）</div></div>
    <div class="kpi danger" onclick="quickFilter('review')"><div class="num">${{reviewCnt}}</div><div class="lbl">⚠️ 99_待人工确认</div></div>
    <div class="kpi blue" onclick="quickFilter('ovr')"><div class="num">${{ovrCnt}}</div><div class="lbl">✏️ 已人工修正条目</div></div>
    <div class="kpi warn" onclick="quickFilter('unknown')"><div class="num">${{unkCnt}}</div><div class="lbl">🎁 纯数字开盲盒</div></div>
    <div class="kpi warn" onclick="quickFilter('dup')"><div class="num">${{dupCnt}}</div><div class="lbl">♻️ 疑似重复副本</div></div>
    <div class="kpi" onclick="quickFilter('mojibake')"><div class="num">${{mojCnt}}</div><div class="lbl">🔧 乱码自动还原</div></div>
    <div class="kpi" onclick="resetToFolderRoot()"><div class="num">${{STATIC_XNB_CNT}} / ${{STATIC_ARCH_CNT}}</div><div class="lbl">📦 XNB解包 / 压缩包</div></div>
  `;
}}

function renderBreadcrumb() {{
  const nav = document.getElementById("navBar");
  if (state.view !== "folder") {{ nav.style.display = "none"; return; }}
  nav.style.display = "flex";
  const fp = state.folderPath;
  let crumbs = `<button class="crumb ${{fp.length===0?'current':''}}" onclick="openFolder([])">🏠 全部目录</button>`;
  const isCharCatFp = fp.length >= 2 && CHAR_CATS.has(fp[0] + "/" + fp[1]);
  for (let i = 0; i < fp.length; i++) {{
    if (i === 2 && isCharCatFp && fp.length >= 4) continue;
    const isLast = i === fp.length - 1;
    let label = fp[i];
    if (i === 3 && isCharCatFp) label = `${{fp[3]}}（${{fp[2]}}）`;
    const targetPath = esc(JSON.stringify(fp.slice(0, i + 1)));
    crumbs += `<span class="crumb-sep">›</span><button class="crumb ${{isLast?'current':''}}" ${{isLast ? '' : `onclick="openFolder(JSON.parse(this.dataset.path))" data-path="${{targetPath}}"`}}>${{esc(label)}}</button>`;
  }}
  const curNode = getNode(fp) || ROOT;
  nav.innerHTML = `
    <div class="nav-left">
      <button class="back-btn" onclick="goUp()" ${{fp.length === 0 ? 'disabled' : ''}}>⬅️ 返回上一级</button>
      ${{crumbs}}
    </div>
    <div style="font-size:12px;color:#6e675f;">当前目录下共 <strong>${{curNode.allItems.length}}</strong> 条 ｜ 可直接在卡片下拉框修改分类</div>
  `;
}}

function renderFolderView() {{
  const area = document.getElementById("contentArea");
  const fp = state.folderPath;
  let node = getNode(fp);
  if (!node) {{
    state.folderPath = [];
    node = ROOT;
  }}

  if (fp.length === 2 && CHAR_CATS.has(fp[0] + "/" + fp[1])) {{
    const groups = [...node.subdirs.values()].sort((a, b) => {{
      const ia = GROUP_ORDER.indexOf(a.name);
      const ib = GROUP_ORDER.indexOf(b.name);
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    }});
    let html = "";
    for (const grp of groups) {{
      const chars = sortSubdirNodes(grp.subdirs.values(), grp.path);
      if (chars.length > 0) {{
        html += `<div class="section-title">🏷️ ${{esc(grp.name)}} <span class="section-sub">（${{chars.length}} 位角色 · ${{grp.allItems.length}} 个条目）</span></div>`;
        html += `<div class="folder-grid">${{chars.map(c => renderFolderCard(c, {{ isCharCard: true, groupLabel: grp.name }})).join("")}}</div>`;
      }}
      if (grp.items.length > 0) {{
        html += `<div class="section-title">📦 ${{esc(grp.name)}} · 直接存放的模组与文件（${{grp.items.length}}）</div>`;
        html += `<div class="grid-view">${{grp.items.map(it => renderItemCard(it, true)).join("")}}</div>`;
      }}
    }}
    if (node.items.length > 0) {{
      html += `<div class="section-title">📄 当前目录直接文件（${{node.items.length}}）</div>`;
      html += `<div class="grid-view">${{node.items.map(it => renderItemCard(it, true)).join("")}}</div>`;
    }}
    area.innerHTML = html || '<div style="text-align:center;padding:48px;color:#888;">该分类下暂无内容</div>';
    return;
  }}

  const subdirs = sortSubdirNodes(node.subdirs.values(), fp);
  let html = "";
  if (subdirs.length > 0) {{
    const secLabel = fp.length === 0 ? "📂 分类总目录（点击任意文件夹逐层浏览）" : `📂 子文件夹（${{subdirs.length}}）`;
    html += `<div class="section-title">${{secLabel}}</div>`;
    html += `<div class="folder-grid">${{subdirs.map(sub => renderFolderCard(sub, {{
      isCharRoot: fp.length === 1 && CHAR_CATS.has(fp[0] + "/" + sub.name)
    }})).join("")}}</div>`;
  }}
  if (node.items.length > 0) {{
    const modCnt = node.items.filter(x => x.kind === "mod_folder" || x.kind === "archive_mod").length;
    const fileCnt = node.items.length - modCnt;
    let label = "📄 当前目录的内容";
    if (modCnt > 0 && fileCnt > 0) label = `📦 当前目录的完整 Mod（${{modCnt}}）与散装文件（${{fileCnt}}）`;
    else if (modCnt > 0) label = `📦 当前目录的完整 Mod 包（${{modCnt}}）`;
    else label = `📄 当前目录的文件（${{fileCnt}}）`;
    html += `<div class="section-title">${{label}}</div>`;
    html += `<div class="grid-view">${{node.items.map(it => renderItemCard(it, true)).join("")}}</div>`;
  }}
  area.innerHTML = html || '<div style="text-align:center;padding:48px;color:#888;">此文件夹为空</div>';
}}

function renderFlatView() {{
  const area = document.getElementById("contentArea");
  const list = filterFlatItems();
  const banner = document.getElementById("filterBanner");

  const manualOvrToggleHtml = state.ovr
    ? `<label style="display:inline-flex;align-items:center;gap:4px;font-size:12px;color:#1d4ed8;background:#eff6ff;border:1px solid #bfdbfe;padding:3px 8px;border-radius:6px;cursor:pointer;">
         <input type="checkbox" ${{state.manualOvrOnly ? "checked" : ""}} onchange="state.manualOvrOnly=this.checked; render();" />
         仅看手动修正（隐藏一键忽略的重复副本）
       </label>`
    : "";

  banner.style.display = "flex";
  banner.innerHTML = `
    <span>🔎 当前列表共显示 <strong>${{list.length}}</strong> / ${{ITEMS.length}} 条${{state.ovr && !state.dup ? '（已按修改时间从新到旧排列）' : '（可勾选多项进行底部批量改分类）'}}</span>
    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
      ${{manualOvrToggleHtml}}
      <button class="mini-btn" onclick="selectAllVisible()">☑️ 全选当前列表</button>
      ${{selectedIds.size > 0 ? '<button class="mini-btn" onclick="clearSelection()">取消全选</button>' : ''}}
      ${{hasActiveFilter() ? '<button class="clear-btn" onclick="resetToFolderRoot()">清空筛选返回文件夹视图</button>' : ''}}
    </div>
  `;

  if (list.length === 0) {{
    area.innerHTML = '<div style="text-align:center;padding:48px;color:#888;">没有符合当前筛选条件的条目</div>';
    return;
  }}

  if (state.view === "card") {{
    area.innerHTML = `<div class="grid-view">${{list.map(it => renderItemCard(it, true)).join("")}}</div>`;
  }} else {{
    const rows = list.map(it => {{
      const isRev = it.category === "{Category.NEEDS_REVIEW}";
      const img = it.thumb ? `<img class="mini-thumb" src="${{esc(it.thumb)}}" onclick="openModalById('${{esc(it.id)}}')" loading="lazy" />` : "—";
      const curSelVal = it._ignored ? IGNORE_CAT : it.category;
      return `<tr class="${{isRev ? 'is-review' : ''}} ${{it._overridden ? 'is-overridden' : ''}}">
        <td><input type="checkbox" class="item-chk" ${{selectedIds.has(it.id) ? "checked" : ""}} onchange="toggleSelect('${{esc(it.id)}}', this.checked)" /></td>
        <td>${{img}}</td>
        <td><strong>${{esc(it.display_name)}}</strong>${{it.zh_translation ? '<br><span style="color:#15803d">译：'+esc(it.zh_translation)+'</span>' : ''}}</td>
        <td>
          ${{renderBadges(it)}}
          <div style="margin-top:5px;display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
            <select style="font-size:11.5px;padding:3px;" onchange="onItemCatChange('${{esc(it.id)}}', this.value)">${{categoryOptionsHtml(curSelVal)}}</select>
            ${{!it._ignored && ROLE_CATS.has(it.category) ? `<button class="mini-btn role-btn" onclick="openItemRolePicker('${{esc(it.id)}}')" title="保持当前大类，直接修改归属角色与模组分组">👤 改角色</button>` : ""}}
            ${{it.duplicate_of ? `<button class="mini-btn keep-btn" onclick="promoteDuplicatePrimary('${{esc(it.id)}}')" title="改留这份作为主本，并将原主本切换为重复副本">⭐ 改留这份</button>` : ""}}
            ${{it._overridden ? `<button class="mini-btn undo" onclick="undoItemOverride('${{esc(it.id)}}')">撤销</button>` : ""}}
          </div>
        </td>
        <td style="color:#166534;font-weight:600">${{it._ignored ? '🚫 已忽略' : esc(it.proposed_rel_path)}}</td>
        <td>${{esc(it.reason)}}</td>
        <td>
          <div style="color:#6b7280;margin-bottom:4px;">${{esc(it.source_path)}}</div>
          <button class="mini-btn" onclick="copyText(this.dataset.src)" data-src="${{esc(it.source_path)}}">📋 复制</button>
        </td>
      </tr>`;
    }}).join("");
    area.innerHTML = `<table class="list-table">
      <thead><tr><th style="width:28px;">选</th><th>预览</th><th>名称与备注</th><th>分类与修改</th><th>拟输出目录</th><th>判断依据</th><th>原路径</th></tr></thead>
      <tbody>${{rows}}</tbody>
    </table>`;
  }}
}}

function renderPills() {{
  const box = document.getElementById("catPills");
  const leafCounts = {{}};
  const topCounts = {{}};
  for (const it of ITEMS) {{
    leafCounts[it.category] = (leafCounts[it.category] || 0) + 1;
    const top = it.category.includes("/") ? it.category.split("/")[0] : it.category;
    topCounts[top] = (topCounts[top] || 0) + 1;
  }}
  const activePath = state.view === "folder"
    ? (state.folderPath.length >= 2 && CAT_SET.has(state.folderPath[0] + "/" + state.folderPath[1])
        ? state.folderPath[0] + "/" + state.folderPath[1]
        : (state.folderPath[0] || "ALL"))
    : state.catFilter;
  const activeTop = activePath === "ALL" ? "ALL" : (activePath.includes("/") ? activePath.split("/")[0] : activePath);

  let html = `<button class="pill ${{activeTop==='ALL'?'active':''}}" onclick="clickCatPill('ALL')">全部 (${{ITEMS.length}})</button>`;
  for (const g of [...TOP_GROUPS, IGNORE_BUCKET_NAME]) {{
    const cnt = topCounts[g] || 0;
    if (cnt === 0 && g !== "{Category.NEEDS_REVIEW}") continue;
    const col = CAT_COLOR_MAP[g === IGNORE_BUCKET_NAME ? IGNORE_CAT : g] || "#475569";
    html += `<button class="pill ${{activeTop===g?'active':''}}" onclick="clickCatPill('${{esc(g)}}')"><span class="dot" style="background:${{col}}"></span>${{esc(g)}} (${{cnt}})</button>`;
  }}

  // Show second-level sub-category pills when viewing 03_美化外观 or 04_新增内容与玩法
  if (activeTop === "03_美化外观" || activeTop === "04_新增内容与玩法") {{
    const subCats = CAT_ORDER.filter(c => c.startsWith(activeTop + "/"));
    html += `<div style="width:100%;display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;padding-top:6px;border-top:1px dashed #e5e0d5;">`;
    html += `<button class="pill ${{activePath===activeTop?'active':''}}" onclick="clickCatPill('${{esc(activeTop)}}')">📂 全部${{esc(activeTop.split('_')[1] || activeTop)}} (${{topCounts[activeTop] || 0}})</button>`;
    for (const sc of subCats) {{
      const cnt = leafCounts[sc] || 0;
      if (cnt === 0) continue;
      const col = CAT_COLOR_MAP[sc] || "#475569";
      const shortLabel = sc.split("/")[1];
      html += `<button class="pill ${{activePath===sc?'active':''}}" onclick="clickCatPill('${{esc(sc)}}')"><span class="dot" style="background:${{col}}"></span>${{esc(shortLabel)}} (${{cnt}})</button>`;
    }}
    html += `</div>`;
  }}
  box.innerHTML = html;
}}

function render() {{
  rebuildData();
  renderKpis();
  document.getElementById("btnUnknown").classList.toggle("active", state.unknown);
  document.getElementById("btnDup").classList.toggle("active", state.dup);
  document.getElementById("btnKo").classList.toggle("active", state.ko);
  document.getElementById("btnMod").classList.toggle("active", state.mod);
  document.getElementById("btnOvr").classList.toggle("active", state.ovr);
  const autoIgnCnt = countAutoDupIgnores();
  const btnIgnDups = document.getElementById("btnIgnoreAllDups");
  if (btnIgnDups) {{
    btnIgnDups.textContent = autoIgnCnt > 0 ? `↩️ 取消忽略全部重复副本 (${{autoIgnCnt}})` : "♻️ 一键忽略所有重复副本";
  }}
  document.getElementById("vFolder").classList.toggle("active", state.view === "folder");
  document.getElementById("vCard").classList.toggle("active", state.view === "card");
  document.getElementById("vTable").classList.toggle("active", state.view === "table");

  renderPills();
  renderBreadcrumb();
  updateBatchBar();

  if (state.view === "folder") {{
    document.getElementById("filterBanner").style.display = "none";
    renderFolderView();
  }} else {{
    renderFlatView();
  }}
}}

document.getElementById("batchCatSelect").innerHTML = categoryOptionsHtml("", "选择目标分类...");
document.getElementById("searchBox").addEventListener("input", e => {{
  state.q = e.target.value;
  if (hasActiveFilter()) {{
    if (state.view === "folder") state.view = state.preferredFlat;
  }} else {{
    state.view = "folder";
  }}
  render();
}});

render();
</script>
</body>
</html>
"""
    output_html.write_text(page, encoding="utf-8")
    prune_unused_thumbs(report, report_dir / "thumbs")
    return output_html


def prune_unused_thumbs(report: ScanReport, thumb_dir: Path) -> int:
    """Remove any unreferenced/stale preview files inside thumb_dir after report.html is written."""
    tdir = Path(thumb_dir)
    if not tdir.is_dir():
        return 0
    tdir_res = tdir.resolve()
    referenced: set[str] = set()
    for it in report.items:
        for p in (it.thumbnail_path, it.preview_full_path):
            if p:
                try:
                    pr = Path(p).resolve()
                    if pr.parent == tdir_res:
                        referenced.add(pr.name.lower())
                except Exception:
                    referenced.add(Path(p).name.lower())

    removed = 0
    for f in tdir.iterdir():
        if not f.is_file():
            continue
        if f.name.lower() not in referenced:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed
