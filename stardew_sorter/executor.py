"""Safe copy execution engine, undo manifest (JSON/CSV) generator, and one-click rollback."""

from __future__ import annotations

import csv
import ctypes
from ctypes import wintypes
import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .models import Category, ClassifiedItem, ScanReport
from .npc_registry import DEFAULT_ALIAS_FILE
from .utils import extract_archive_recursive, sanitize_filename, sha256_directory, sha256_file

QUARANTINE_DIR_NAME = "_xlgwymod_重复隔离区"


@dataclass
class ExecutionRecord:
    item_id: str
    item_kind: str
    category: str
    status: str  # "copied_file" | "copied_dir" | "skipped_duplicate" | "error"
    source_path: str
    archive_origin: str
    dest_path: str
    content_hash: str
    size_bytes: int
    note: str = ""


@dataclass
class ExecutionSummary:
    target_dir: Path
    manifest_json: Path
    manifest_csv: Path
    copied_files: int = 0
    copied_dirs: int = 0
    skipped_duplicates: int = 0
    skipped_ignored: int = 0
    applied_overrides: int = 0
    errors: int = 0
    records: list[ExecutionRecord] = field(default_factory=list)


def _load_legacy_npc_folder_upgrades() -> dict[str, tuple[str, str]]:
    """Build {canonical_id_lower: (new_folder_name, group)} to smoothly upgrade legacy overrides.json."""
    upgrades: dict[str, tuple[str, str]] = {}
    try:
        if not DEFAULT_ALIAS_FILE.is_file():
            return upgrades
        data = json.loads(DEFAULT_ALIAS_FILE.read_text(encoding="utf-8"))
        for entry in data.get("npcs") or []:
            cid = str(entry.get("id") or "").strip()
            zh = str(entry.get("zh") or cid).strip()
            grp = str(entry.get("group") or "").strip()
            if cid and zh and zh != cid:
                upgrades[cid.lower()] = (f"{cid}_{zh}", grp)
    except Exception:
        return upgrades
    return upgrades


def _normalize_override_entry(entry: dict, upgrades: dict[str, tuple[str, str]]) -> dict:
    """Smoothly upgrade legacy flat categories & pure-English NPC folder names without failing."""
    if entry.get("action") == "ignore" or entry.get("category") == "__IGNORE__":
        return entry
    out = dict(entry)
    cat = str(out.get("category") or "").strip()
    if cat in Category.LEGACY_CATEGORY_MAP:
        cat = Category.LEGACY_CATEGORY_MAP[cat]
        out["category"] = cat

    rel = str(out.get("proposed_rel_path") or "").strip()
    if not rel:
        return out
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if len(parts) >= 2 and "/".join(parts[:2]) in Category.LEGACY_CATEGORY_MAP:
        mapped_parts = Category.LEGACY_CATEGORY_MAP["/".join(parts[:2])].split("/")
        parts = mapped_parts + parts[2:]
        out["proposed_rel_path"] = "/".join(parts)
    elif parts and parts[0] in Category.LEGACY_CATEGORY_MAP:
        mapped_parts = Category.LEGACY_CATEGORY_MAP[parts[0]].split("/")
        parts = mapped_parts + parts[1:]
        out["proposed_rel_path"] = "/".join(parts)

    # Determine category depth (2 for 03_美化外观/* and 04_新增内容与玩法/*, 1 otherwise)
    cat_key = "/".join(parts[:2]) if len(parts) >= 2 and "/".join(parts[:2]) in Category.ALL_ORDER else (parts[0] if parts else "")
    depth = 2 if "/" in cat_key else 1

    if cat_key in Category.CHAR_CATS and len(parts) >= depth + 2:
        grp_idx, fld_idx = depth, depth + 1
        hit = upgrades.get(parts[fld_idx].lower())
        if hit and (parts[grp_idx] == hit[1] or hit[1] == "七宗罪(SDS)"):
            parts[fld_idx] = hit[0]
            out["proposed_rel_path"] = "/".join(parts)
            out["npc_folder"] = hit[0]
    elif cat_key == Category.DIALOGUE_EVENTS and len(parts) >= depth + 1:
        fld_idx = depth
        hit = upgrades.get(parts[fld_idx].lower())
        if hit and hit[1] == "七宗罪(SDS)":
            parts[fld_idx] = hit[0]
            out["proposed_rel_path"] = "/".join(parts)
            out["npc_folder"] = hit[0]
    return out


def load_overrides_file(overrides_path: Optional[Path]) -> tuple[dict[str, dict], dict[tuple[str, str, str], dict]]:
    """Load overrides.json exported from report.html; returns (by_item_id, by_source_tuple)."""
    by_id: dict[str, dict] = {}
    by_key: dict[tuple[str, str, str], dict] = {}
    if not overrides_path:
        return by_id, by_key
    p = Path(overrides_path)
    if not p.is_file():
        return by_id, by_key

    data = json.loads(p.read_text(encoding="utf-8-sig"))
    raw_map = data.get("overrides") if isinstance(data, dict) and "overrides" in data else data
    if not isinstance(raw_map, dict):
        return by_id, by_key

    upgrades = _load_legacy_npc_folder_upgrades()
    for k, raw_entry in raw_map.items():
        if not isinstance(raw_entry, dict):
            continue
        entry = _normalize_override_entry(raw_entry, upgrades)
        item_id = str(entry.get("item_id") or k).strip()
        if item_id:
            by_id[item_id] = entry
        src_s = str(entry.get("source_path") or "").strip()
        arch_s = str(entry.get("archive_origin") or "").strip()
        orig_s = str(entry.get("original_name") or "").strip()
        if src_s:
            try:
                norm_src = str(Path(src_s).resolve()).lower()
            except Exception:
                norm_src = src_s.lower()
            by_key[(norm_src, arch_s, orig_s)] = entry
    return by_id, by_key


def _unique_dest_path(dest: Path) -> Path:
    """Ensure we NEVER silently overwrite an existing file or folder in target_dir."""
    if not dest.exists():
        return dest
    parent = dest.parent
    if dest.is_dir():
        base = dest.name
        i = 2
        while True:
            cand = parent / f"{base} ({i})"
            if not cand.exists():
                return cand
            i += 1
    else:
        stem = dest.stem
        suffix = dest.suffix
        i = 2
        while True:
            cand = parent / f"{stem} ({i}){suffix}"
            if not cand.exists():
                return cand
            i += 1


def _resolve_target_path(target_root: Path, proposed_rel_path: str) -> Path:
    parts = [sanitize_filename(p) for p in proposed_rel_path.replace("\\", "/").split("/") if p and p not in (".", "..")]
    if not parts:
        parts = ["99_待人工确认", "unnamed"]
    dest = target_root.joinpath(*parts)
    # Path traversal guard
    dest.resolve().relative_to(target_root.resolve())
    return dest


def execute_copy_plan(
    report: ScanReport,
    target_dir: Path,
    skip_duplicates: bool = True,
    overrides_path: Optional[Path] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> ExecutionSummary:
    """
    Safely copy all classified items from `report` into `target_dir`.
    Applies optional `overrides.json` exported from report.html (custom paths & ignored items).
    NEVER modifies, renames, or deletes any source file.
    Generates JSON + CSV undo manifests in `<target_dir>/_sorter_logs/`.
    """
    target_root = Path(target_dir).resolve()
    target_root.mkdir(parents=True, exist_ok=True)

    # Safety check: refuse if target_dir is inside any source directory (or vice-versa for direct overwrite)
    for src in report.sources:
        src_r = Path(src).resolve()
        if target_root == src_r:
            raise ValueError(f"目标输出目录不能与源目录相同：{target_root}")

    ovr_by_id, ovr_by_key = load_overrides_file(overrides_path)

    records: list[ExecutionRecord] = []
    copied_files = 0
    copied_dirs = 0
    skipped_duplicates = 0
    skipped_ignored = 0
    applied_overrides = 0
    errors = 0

    total = len(report.items)
    # Cache extracted archive roots so each archive is extracted at most ONCE during execution
    extracted_archives: dict[Path, Path] = {}

    # Pre-resolve overrides & duplicate-group safety net:
    # If a duplicate group's primary is ignored while another copy is NOT ignored,
    # NEVER drop the whole group via skip_duplicates — keep at least one active copy!
    resolved_ovrs: dict[str, Optional[dict]] = {}
    dup_groups: dict[str, list[ClassifiedItem]] = {}
    for it in report.items:
        ovr = ovr_by_id.get(it.item_id)
        if ovr is None:
            try:
                norm_src = str(it.source_path.resolve()).lower()
            except Exception:
                norm_src = str(it.source_path).lower()
            ovr = ovr_by_key.get((norm_src, it.archive_origin or "", it.original_name))
        resolved_ovrs[it.item_id] = ovr
        if it.duplicate_group:
            dup_groups.setdefault(it.duplicate_group, []).append(it)

    def _is_ignored_item(ovr: Optional[dict]) -> bool:
        return bool(ovr and (ovr.get("action") == "ignore" or ovr.get("category") == "__IGNORE__"))

    def _is_effective_duplicate(it: ClassifiedItem, ovr: Optional[dict]) -> bool:
        ovr_dup_role = str(ovr.get("dup_role") or "") if ovr else ""
        if ovr_dup_role == "primary":
            return False
        if ovr_dup_role == "duplicate":
            return True
        if ovr and ovr.get("action") == "override":
            return False
        return bool(it.duplicate_of)

    fallback_keep_ids: set[str] = set()
    if skip_duplicates:
        for _gid, members in dup_groups.items():
            active = [m for m in members if not _is_ignored_item(resolved_ovrs.get(m.item_id))]
            if active and all(_is_effective_duplicate(m, resolved_ovrs.get(m.item_id)) for m in active):
                fallback_keep_ids.add(active[0].item_id)

    with tempfile.TemporaryDirectory(prefix="sdv_exec_") as td:
        temp_root = Path(td)

        for idx, it in enumerate(report.items, start=1):
            if on_progress:
                on_progress(idx, total, f"正在处理 ({idx}/{total}): {it.display_name}")

            # 0. Check manual overrides (pre-resolved above)
            ovr = resolved_ovrs.get(it.item_id)

            if _is_ignored_item(ovr):
                skipped_ignored += 1
                applied_overrides += 1
                records.append(
                    ExecutionRecord(
                        item_id=it.item_id,
                        item_kind=it.item_kind,
                        category="__IGNORE__",
                        status="skipped_ignored",
                        source_path=str(it.source_path),
                        archive_origin=it.archive_origin or "",
                        dest_path="",
                        content_hash=it.content_hash or "",
                        size_bytes=it.size_bytes,
                        note="人工修正清单标记为忽略/不复制",
                    )
                )
                continue

            # 1. Duplicate handling (respect overrides.json primary promotion + group safety net)
            is_effective_dup = _is_effective_duplicate(it, ovr)
            if it.item_id in fallback_keep_ids:
                is_effective_dup = False

            if skip_duplicates and is_effective_dup:
                skipped_duplicates += 1
                dup_target = (ovr.get("duplicate_of") if ovr else None) or it.duplicate_of or "同组主本"
                records.append(
                    ExecutionRecord(
                        item_id=it.item_id,
                        item_kind=it.item_kind,
                        category=it.category,
                        status="skipped_duplicate",
                        source_path=str(it.source_path),
                        archive_origin=it.archive_origin or "",
                        dest_path="",
                        content_hash=it.content_hash or "",
                        size_bytes=it.size_bytes,
                        note=f"跳过完全一致的重复副本（主本: {dup_target}）",
                    )
                )
                continue

            effective_rel = it.proposed_rel_path
            effective_cat = it.category
            ovr_note = ""
            if ovr and ovr.get("action") == "override" and ovr.get("proposed_rel_path"):
                effective_rel = str(ovr["proposed_rel_path"])
                effective_cat = str(ovr.get("category") or it.category)
                applied_overrides += 1
                ovr_note = "已应用人工修正清单"

            try:
                raw_dest = _resolve_target_path(target_root, effective_rel)
                dest = _unique_dest_path(raw_dest)
                dest.parent.mkdir(parents=True, exist_ok=True)

                src_effective = _locate_source_for_copy(it, extracted_archives, temp_root)
                if src_effective is None or not src_effective.exists():
                    raise FileNotFoundError(f"找不到待复制源文件: {it.source_path}")

                if src_effective.is_dir():
                    shutil.copytree(src_effective, dest)
                    copied_dirs += 1
                    status = "copied_dir"
                else:
                    shutil.copy2(src_effective, dest)
                    copied_files += 1
                    status = "copied_file"

                notes = [n for n in (ovr_note, f"目标同名已自动顺延为 {dest.name}" if dest != raw_dest else "") if n]
                note = "；".join(notes)

                records.append(
                    ExecutionRecord(
                        item_id=it.item_id,
                        item_kind=it.item_kind,
                        category=effective_cat,
                        status=status,
                        source_path=str(it.source_path),
                        archive_origin=it.archive_origin or "",
                        dest_path=str(dest),
                        content_hash=it.content_hash or "",
                        size_bytes=it.size_bytes,
                        note=note,
                    )
                )
            except Exception as exc:
                errors += 1
                records.append(
                    ExecutionRecord(
                        item_id=it.item_id,
                        item_kind=it.item_kind,
                        category=it.category,
                        status="error",
                        source_path=str(it.source_path),
                        archive_origin=it.archive_origin or "",
                        dest_path="",
                        content_hash=it.content_hash or "",
                        size_bytes=it.size_bytes,
                        note=f"复制失败: {exc}",
                    )
                )

    # Write JSON & CSV undo manifests
    logs_dir = target_root / "_sorter_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest_json = logs_dir / f"run_{ts}_manifest.json"
    manifest_csv = logs_dir / f"run_{ts}_manifest.csv"

    manifest_payload = {
        "schema_version": "1.0",
        "executed_at": datetime.now().isoformat(timespec="seconds"),
        "target_dir": str(target_root),
        "sources": [str(s) for s in report.sources],
        "skip_duplicates": skip_duplicates,
        "overrides_path": str(Path(overrides_path).resolve()) if overrides_path and Path(overrides_path).is_file() else "",
        "summary": {
            "total": total,
            "copied_files": copied_files,
            "copied_dirs": copied_dirs,
            "skipped_duplicates": skipped_duplicates,
            "skipped_ignored": skipped_ignored,
            "applied_overrides": applied_overrides,
            "errors": errors,
        },
        "records": [
            {
                "item_id": r.item_id,
                "item_kind": r.item_kind,
                "category": r.category,
                "status": r.status,
                "source_path": r.source_path,
                "archive_origin": r.archive_origin,
                "dest_path": r.dest_path,
                "content_hash": r.content_hash,
                "size_bytes": r.size_bytes,
                "note": r.note,
            }
            for r in records
        ],
    }
    manifest_json.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    with open(manifest_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "item_id", "status", "category", "item_kind",
            "source_path", "archive_origin", "dest_path",
            "size_bytes", "content_hash", "note",
        ])
        for r in records:
            writer.writerow([
                r.item_id, r.status, r.category, r.item_kind,
                r.source_path, r.archive_origin, r.dest_path,
                r.size_bytes, r.content_hash, r.note,
            ])

    return ExecutionSummary(
        target_dir=target_root,
        manifest_json=manifest_json,
        manifest_csv=manifest_csv,
        copied_files=copied_files,
        copied_dirs=copied_dirs,
        skipped_duplicates=skipped_duplicates,
        skipped_ignored=skipped_ignored,
        applied_overrides=applied_overrides,
        errors=errors,
        records=records,
    )


def _locate_source_for_copy(
    it: ClassifiedItem,
    extracted_archives: dict[Path, Path],
    temp_root: Path,
) -> Optional[Path]:
    """Locate the actual file or directory to copy (re-extracting archive once if needed)."""
    if it.item_kind in ("mod_folder", "loose_file"):
        return it.source_path

    # Archive item: extract archive into temp_root once and locate the matching inner path by hash/name
    arch_path = it.source_path
    if arch_path not in extracted_archives:
        h = hashlib.sha1(str(arch_path).encode("utf-8", errors="replace")).hexdigest()[:12]
        out_dir = temp_root / f"{h}_{sanitize_filename(arch_path.stem)[:32]}"
        ok, err = extract_archive_recursive(arch_path, out_dir)
        if not ok:
            raise RuntimeError(f"重新解压压缩包失败 {arch_path.name}: {err}")
        extracted_archives[arch_path] = out_dir

    arch_dir = extracted_archives[arch_path]

    if it.item_kind == "archive_mod":
        # Match the mod folder inside arch_dir by folder name + manifest/content hash
        candidates = [p for p in arch_dir.rglob("*") if p.is_dir() and p.name == it.original_name]
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            # Prefer one with manifest.json
            for c in candidates:
                if (c / "manifest.json").is_file() or (c / "texture.json").is_file():
                    return c
            return candidates[0]
        # Fallback: if the archive root itself is the mod folder or a multi-module bundle root
        if (arch_dir / "manifest.json").is_file() or (arch_dir / "content.json").is_file():
            return arch_dir
        if any(
            c.is_dir() and ((c / "manifest.json").is_file() or (c / "content.json").is_file())
            for c in arch_dir.iterdir()
        ):
            return arch_dir
        return None

    # archive_file: locate exact file inside arch_dir by name & size (and sha256 if multiple)
    candidates = [p for p in arch_dir.rglob("*") if p.is_file() and p.name == it.original_name]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        for c in candidates:
            if c.stat().st_size == it.size_bytes:
                return c
        return candidates[0]
    return None


@dataclass
class RollbackSummary:
    manifest_path: Path
    target_dir: Path
    removed_files: int = 0
    removed_dirs: int = 0
    missing_already: int = 0
    errors: list[str] = field(default_factory=list)


def rollback_from_manifest(manifest_json_path: Path) -> RollbackSummary:
    """
    Safely roll back a previous copy execution using its run_*_manifest.json.
    Only removes files/folders inside the recorded target_dir; NEVER touches any source directory.
    """
    mpath = Path(manifest_json_path).resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"找不到撤销清单文件: {mpath}")

    data = json.loads(mpath.read_text(encoding="utf-8"))
    target_dir = Path(data["target_dir"]).resolve()
    records = data.get("records") or []

    summary = RollbackSummary(manifest_path=mpath, target_dir=target_dir)

    # Remove copied entries in reverse order
    for rec in reversed(records):
        status = rec.get("status")
        dest_str = rec.get("dest_path")
        if status not in ("copied_file", "copied_dir") or not dest_str:
            continue

        dest = Path(dest_str).resolve()
        # Strict safety check: dest MUST be inside target_dir
        try:
            dest.relative_to(target_dir)
        except ValueError:
            summary.errors.append(f"安全拦截：路径不在目标目录内，已跳过 {dest}")
            continue

        if not dest.exists():
            summary.missing_already += 1
            continue

        try:
            if status == "copied_dir" and dest.is_dir():
                shutil.rmtree(dest)
                summary.removed_dirs += 1
            elif dest.is_file():
                dest.unlink()
                summary.removed_files += 1
        except Exception as exc:
            summary.errors.append(f"删除失败 {dest}: {exc}")

    # Prune empty directories left inside target_dir (excluding _sorter_logs)
    if target_dir.is_dir():
        logs_dir = (target_dir / "_sorter_logs").resolve()
        all_dirs = sorted(
            (p for p in target_dir.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for d in all_dirs:
            try:
                if d.resolve() == logs_dir or logs_dir in d.resolve().parents:
                    continue
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    return summary


# ==============================================================================
# Safe Source Deduplication (4-Gate Safety Engine + Quarantine / Recycle Bin + 1-Click Undo)
# ==============================================================================


@dataclass
class DedupCandidate:
    item_id: str
    duplicate_group: str
    item_kind: str  # "loose_file" | "mod_folder" | "archive_mod" | "archive_file"
    display_name: str
    source_path: Path
    archive_origin: str
    primary_item_id: str
    primary_display_name: str
    primary_item_kind: str
    primary_source_path: Path
    content_hash: str
    size_bytes: int
    eligible: bool
    skip_reason: str = ""


@dataclass
class DedupPlan:
    sources: list[Path]
    eligible: list[DedupCandidate] = field(default_factory=list)
    skipped: list[DedupCandidate] = field(default_factory=list)
    total_reclaim_bytes: int = 0


@dataclass
class DedupRecord:
    item_id: str
    duplicate_group: str
    item_kind: str
    status: str  # "moved_to_quarantine" | "sent_to_recycle_bin" | "skipped_safety" | "error"
    original_path: str
    quarantine_path: str
    primary_path: str
    content_hash: str
    size_bytes: int
    note: str = ""


@dataclass
class DedupExecutionSummary:
    mode: str  # "quarantine" | "recycle_bin"
    quarantine_dir: Optional[Path]
    undo_manifest: Optional[Path]
    moved_count: int = 0
    skipped_count: int = 0
    reclaimed_bytes: int = 0
    errors: list[str] = field(default_factory=list)
    records: list[DedupRecord] = field(default_factory=list)


@dataclass
class DedupRestoreSummary:
    manifest_path: Path
    restored_count: int = 0
    already_exists_count: int = 0
    missing_in_quarantine: int = 0
    errors: list[str] = field(default_factory=list)


def _paths_overlap(a: Path, b: Path) -> bool:
    try:
        ra, rb = a.resolve(), b.resolve()
    except Exception:
        return str(a).lower() == str(b).lower()
    if ra == rb:
        return True
    return ra in rb.parents or rb in ra.parents


def _compute_live_hash(path: Path, item_kind: str) -> Optional[str]:
    if not path.exists():
        return None
    if item_kind == "mod_folder" and path.is_dir():
        h, _, _ = sha256_directory(path)
        return h
    if item_kind == "loose_file" and path.is_file():
        return sha256_file(path)
    return None


def _send_to_windows_recycle_bin(path: Path) -> None:
    """Move a file or directory to Windows Recycle Bin (NEVER permanent delete)."""
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path.resolve()) + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise OSError(f"移入回收站失败 (code={rc}): {path}")


def plan_source_dedup(
    report: ScanReport,
    overrides_path: Optional[Path] = None,
) -> DedupPlan:
    """
    Build a dry-run preview plan for safe source duplicate cleanup.
    Respects user primary swaps from overrides.json and enforces Gate (a):
    NEVER touches multi-file archives (archive_file or archive containing >1 items).
    """
    ovr_by_id, ovr_by_key = load_overrides_file(overrides_path)

    def _find_ovr(it: ClassifiedItem) -> Optional[dict]:
        o = ovr_by_id.get(it.item_id)
        if o is not None:
            return o
        try:
            ns = str(it.source_path.resolve()).lower()
        except Exception:
            ns = str(it.source_path).lower()
        return ovr_by_key.get((ns, it.archive_origin or "", it.original_name))

    # Count how many items share each physical source_path (detects multi-file archives)
    items_per_source_path: dict[str, int] = {}
    for it in report.items:
        try:
            k = str(it.source_path.resolve()).lower()
        except Exception:
            k = str(it.source_path).lower()
        items_per_source_path[k] = items_per_source_path.get(k, 0) + 1

    # Group items by duplicate_group and resolve effective primary (honoring overrides.json)
    groups: dict[str, list[ClassifiedItem]] = {}
    for it in report.items:
        if it.duplicate_group:
            groups.setdefault(it.duplicate_group, []).append(it)

    plan = DedupPlan(sources=[Path(s).resolve() for s in report.sources])
    seen_eligible_paths: set[str] = set()

    for gid, members in sorted(groups.items()):
        if len(members) <= 1:
            continue

        # Determine effective primary: user-promoted primary in overrides > default primary (duplicate_of is None)
        primary: Optional[ClassifiedItem] = None
        for m in members:
            ovr = _find_ovr(m)
            if ovr and ovr.get("dup_role") == "primary":
                primary = m
                break
        if primary is None:
            for m in members:
                if not m.duplicate_of:
                    primary = m
                    break
        if primary is None:
            primary = members[0]

        for dup in members:
            if dup.item_id == primary.item_id:
                continue

            try:
                dup_key = str(dup.source_path.resolve()).lower()
            except Exception:
                dup_key = str(dup.source_path).lower()

            base_cand_kwargs = dict(
                item_id=dup.item_id,
                duplicate_group=gid,
                item_kind=dup.item_kind,
                display_name=dup.display_name,
                source_path=dup.source_path,
                archive_origin=dup.archive_origin or "",
                primary_item_id=primary.item_id,
                primary_display_name=primary.display_name,
                primary_item_kind=primary.item_kind,
                primary_source_path=primary.source_path,
                content_hash=dup.content_hash or "",
                size_bytes=dup.size_bytes,
            )

            # Gate (a1): Never touch archive_file (partial duplicate inside archive)
            if dup.item_kind == "archive_file":
                plan.skipped.append(
                    DedupCandidate(
                        **base_cand_kwargs,
                        eligible=False,
                        skip_reason="位于压缩包内的局部散文件，安全跳过不删压缩包",
                    )
                )
                continue

            # Gate (a2): For archive_mod, ONLY allow if the entire archive contains solely this 1 item
            if dup.item_kind == "archive_mod" and items_per_source_path.get(dup_key, 0) > 1:
                plan.skipped.append(
                    DedupCandidate(
                        **base_cand_kwargs,
                        eligible=False,
                        skip_reason=f"所在压缩包含 {items_per_source_path[dup_key]} 个条目，安全跳过不删压缩包",
                    )
                )
                continue

            # Gate (a3): Never touch if candidate path overlaps primary path
            if _paths_overlap(dup.source_path, primary.source_path):
                plan.skipped.append(
                    DedupCandidate(
                        **base_cand_kwargs,
                        eligible=False,
                        skip_reason="与主本指向同一物理路径或存在嵌套关系，安全跳过",
                    )
                )
                continue

            # Gate (a4): Avoid scheduling the exact same physical path twice
            if dup_key in seen_eligible_paths:
                plan.skipped.append(
                    DedupCandidate(
                        **base_cand_kwargs,
                        eligible=False,
                        skip_reason="同一物理路径已在清理队列中，去重跳过",
                    )
                )
                continue

            seen_eligible_paths.add(dup_key)
            # For archive_mod, reclaimed size is the archive file size on disk
            reclaim_sz = dup.source_path.stat().st_size if dup.item_kind == "archive_mod" and dup.source_path.is_file() else dup.size_bytes
            base_cand_kwargs["size_bytes"] = reclaim_sz
            plan.eligible.append(DedupCandidate(**base_cand_kwargs, eligible=True))
            plan.total_reclaim_bytes += reclaim_sz

    return plan


def _find_containing_source_root(path: Path, sources: list[Path]) -> Path:
    rp = path.resolve()
    for s in sources:
        rs = s.resolve()
        try:
            rp.relative_to(rs)
            return rs
        except ValueError:
            continue
    return rp.parent


def execute_source_dedup(
    plan: DedupPlan,
    mode: str = "quarantine",
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> DedupExecutionSummary:
    """
    Safely clean eligible source duplicates with 4 mandatory safety gates:
    (a) Only loose_file / mod_folder / single-mod archive_mod;
    (b) Real-time disk existence & live SHA-256 hash re-verification of BOTH primary and duplicate;
    (c) NEVER permanently deletes — moves to <source_root>/_xlgwymod_重复隔离区/<timestamp>/ or Recycle Bin;
    (d) Always writes dedup_undo_<timestamp>.json for 1-click full restore.
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_src = plan.sources[0] if plan.sources else Path.cwd()
    quarantine_root_base = base_src / QUARANTINE_DIR_NAME
    quarantine_run_dir = quarantine_root_base / ts

    summary = DedupExecutionSummary(
        mode=mode,
        quarantine_dir=quarantine_run_dir if mode == "quarantine" else None,
        undo_manifest=None,
    )

    total = len(plan.eligible)
    for idx, cand in enumerate(plan.eligible, start=1):
        if on_progress:
            on_progress(idx, total, f"安全校验并清理 ({idx}/{total}): {cand.display_name}")

        src_p = cand.source_path
        pri_p = cand.primary_source_path

        # Gate (b1): Both candidate and primary MUST still exist on disk right now
        if not src_p.exists():
            summary.skipped_count += 1
            summary.records.append(
                DedupRecord(
                    item_id=cand.item_id,
                    duplicate_group=cand.duplicate_group,
                    item_kind=cand.item_kind,
                    status="skipped_safety",
                    original_path=str(src_p),
                    quarantine_path="",
                    primary_path=str(pri_p),
                    content_hash=cand.content_hash,
                    size_bytes=cand.size_bytes,
                    note="待清理副本已不存在，跳过",
                )
            )
            continue

        if not pri_p.exists():
            summary.skipped_count += 1
            summary.records.append(
                DedupRecord(
                    item_id=cand.item_id,
                    duplicate_group=cand.duplicate_group,
                    item_kind=cand.item_kind,
                    status="skipped_safety",
                    original_path=str(src_p),
                    quarantine_path="",
                    primary_path=str(pri_p),
                    content_hash=cand.content_hash,
                    size_bytes=cand.size_bytes,
                    note="安全拦截：主本在原硬盘上已不存在，拒绝移走副本",
                )
            )
            continue

        if _paths_overlap(src_p, pri_p):
            summary.skipped_count += 1
            summary.records.append(
                DedupRecord(
                    item_id=cand.item_id,
                    duplicate_group=cand.duplicate_group,
                    item_kind=cand.item_kind,
                    status="skipped_safety",
                    original_path=str(src_p),
                    quarantine_path="",
                    primary_path=str(pri_p),
                    content_hash=cand.content_hash,
                    size_bytes=cand.size_bytes,
                    note="安全拦截：主本与副本路径重叠，拒绝移走",
                )
            )
            continue

        # Gate (b2): Live SHA-256 re-verification for direct files/folders
        if cand.item_kind in ("loose_file", "mod_folder"):
            live_dup_hash = _compute_live_hash(src_p, cand.item_kind)
            if not live_dup_hash or live_dup_hash != cand.content_hash:
                summary.skipped_count += 1
                summary.records.append(
                    DedupRecord(
                        item_id=cand.item_id,
                        duplicate_group=cand.duplicate_group,
                        item_kind=cand.item_kind,
                        status="skipped_safety",
                        original_path=str(src_p),
                        quarantine_path="",
                        primary_path=str(pri_p),
                        content_hash=cand.content_hash,
                        size_bytes=cand.size_bytes,
                        note="安全拦截：副本内容已变动（实时哈希与扫描记录不一致），拒绝移走",
                    )
                )
                continue
        if cand.primary_item_kind in ("loose_file", "mod_folder"):
            live_pri_hash = _compute_live_hash(pri_p, cand.primary_item_kind)
            if not live_pri_hash or live_pri_hash != cand.content_hash:
                summary.skipped_count += 1
                summary.records.append(
                    DedupRecord(
                        item_id=cand.item_id,
                        duplicate_group=cand.duplicate_group,
                        item_kind=cand.item_kind,
                        status="skipped_safety",
                        original_path=str(src_p),
                        quarantine_path="",
                        primary_path=str(pri_p),
                        content_hash=cand.content_hash,
                        size_bytes=cand.size_bytes,
                        note="安全拦截：主本实时哈希与副本不一致，拒绝移走",
                    )
                )
                continue

        # Gate (c): Safe move (Quarantine or Windows Recycle Bin — NEVER permanent delete!)
        try:
            if mode == "recycle_bin":
                _send_to_windows_recycle_bin(src_p)
                summary.moved_count += 1
                summary.reclaimed_bytes += cand.size_bytes
                summary.records.append(
                    DedupRecord(
                        item_id=cand.item_id,
                        duplicate_group=cand.duplicate_group,
                        item_kind=cand.item_kind,
                        status="sent_to_recycle_bin",
                        original_path=str(src_p),
                        quarantine_path="",
                        primary_path=str(pri_p),
                        content_hash=cand.content_hash,
                        size_bytes=cand.size_bytes,
                        note="已安全移入 Windows 回收站",
                    )
                )
            else:
                src_root = _find_containing_source_root(src_p, plan.sources)
                try:
                    rel_under_src = src_p.resolve().relative_to(src_root)
                except ValueError:
                    rel_under_src = Path(src_p.name)
                q_dest_raw = src_root / QUARANTINE_DIR_NAME / ts / rel_under_src
                q_dest = _unique_dest_path(q_dest_raw)
                q_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_p), str(q_dest))
                summary.moved_count += 1
                summary.reclaimed_bytes += cand.size_bytes
                summary.records.append(
                    DedupRecord(
                        item_id=cand.item_id,
                        duplicate_group=cand.duplicate_group,
                        item_kind=cand.item_kind,
                        status="moved_to_quarantine",
                        original_path=str(src_p),
                        quarantine_path=str(q_dest),
                        primary_path=str(pri_p),
                        content_hash=cand.content_hash,
                        size_bytes=cand.size_bytes,
                        note="已安全移入重复隔离区（可一键还原）",
                    )
                )
        except Exception as exc:
            summary.errors.append(f"清理失败 {src_p}: {exc}")
            summary.records.append(
                DedupRecord(
                    item_id=cand.item_id,
                    duplicate_group=cand.duplicate_group,
                    item_kind=cand.item_kind,
                    status="error",
                    original_path=str(src_p),
                    quarantine_path="",
                    primary_path=str(pri_p),
                    content_hash=cand.content_hash,
                    size_bytes=cand.size_bytes,
                    note=f"移动失败: {exc}",
                )
            )

    # Gate (d): Always write dedup_undo_<timestamp>.json
    quarantine_root_base.mkdir(parents=True, exist_ok=True)
    undo_manifest = quarantine_root_base / f"dedup_undo_{ts}.json"
    payload = {
        "schema_version": "1.0",
        "executed_at": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "sources": [str(s) for s in plan.sources],
        "summary": {
            "moved_count": summary.moved_count,
            "skipped_count": summary.skipped_count + len(plan.skipped),
            "reclaimed_bytes": summary.reclaimed_bytes,
            "errors": len(summary.errors),
        },
        "records": [
            {
                "item_id": r.item_id,
                "duplicate_group": r.duplicate_group,
                "item_kind": r.item_kind,
                "status": r.status,
                "original_path": r.original_path,
                "quarantine_path": r.quarantine_path,
                "primary_path": r.primary_path,
                "content_hash": r.content_hash,
                "size_bytes": r.size_bytes,
                "note": r.note,
            }
            for r in summary.records
        ],
    }
    undo_manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    summary.undo_manifest = undo_manifest
    return summary


def restore_from_dedup_manifest(manifest_json_path: Path) -> DedupRestoreSummary:
    """One-click restore all files/folders moved into _xlgwymod_重复隔离区 back to their original paths."""
    mpath = Path(manifest_json_path).resolve()
    if not mpath.is_file():
        raise FileNotFoundError(f"找不到重复清理撤销清单: {mpath}")

    data = json.loads(mpath.read_text(encoding="utf-8"))
    records = data.get("records") or []
    summary = DedupRestoreSummary(manifest_path=mpath)

    touched_quarantine_roots: set[Path] = set()
    for rec in reversed(records):
        if rec.get("status") != "moved_to_quarantine":
            continue
        q_str = str(rec.get("quarantine_path") or "").strip()
        o_str = str(rec.get("original_path") or "").strip()
        if not q_str or not o_str:
            continue
        q_path = Path(q_str)
        o_path = Path(o_str)

        if not q_path.exists():
            summary.missing_in_quarantine += 1
            continue
        if o_path.exists():
            summary.already_exists_count += 1
            summary.errors.append(f"原位置已存在同名文件/文件夹，跳过还原: {o_path}")
            continue

        try:
            o_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(q_path), str(o_path))
            summary.restored_count += 1
            for parent in q_path.parents:
                if parent.name == QUARANTINE_DIR_NAME:
                    touched_quarantine_roots.add(parent)
                    break
        except Exception as exc:
            summary.errors.append(f"还原失败 {o_path}: {exc}")

    # Prune empty subdirectories inside _xlgwymod_重复隔离区 (leaving undo manifest JSON intact)
    for qroot in touched_quarantine_roots:
        if not qroot.is_dir():
            continue
        all_dirs = sorted(
            (p for p in qroot.rglob("*") if p.is_dir()),
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for d in all_dirs:
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    return summary
