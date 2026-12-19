"""Core multi-source scanner, wrapper peeler, 3-tier classification engine, and duplicate detector."""

from __future__ import annotations

from difflib import SequenceMatcher
import hashlib
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import json5
from PIL import Image

from .models import Category, ClassifiedItem, NpcInfo, ScanReport
from .npc_registry import NpcRegistry
from .translator import KoreanTranslator
from .utils import (
    ARCHIVE_EXTS,
    contains_hangul,
    extract_archive_recursive,
    extract_number_from_pure_folder,
    is_pure_number_folder,
    normalize_fullwidth,
    read_png_dimensions,
    sanitize_filename,
    sha256_directory,
    sha256_file,
    try_fix_korean_mojibake,
)
from .vanilla_index import VanillaIndex, classify_asset_path
from .xnb_bridge import XnbUnpackResult, unpack_xnb_batch

# Files to silently ignore when scanning loose files (still preserved inside atomic mod folders)
IGNORED_LOOSE_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
IGNORED_LOOSE_EXTS = {".txt", ".md", ".url", ".lnk", ".pdf", ".doc", ".docx", ".ini", ".log", ".bak"}

# Post-ID folders typically have >= 3 digits (e.g. 2477, 117782, 205782 (2), 20240512).
# 1-2 digit folders like "1", "2", "3" inside a character folder are manual version indexes.
POST_ID_RE = re.compile(r"^\s*(\d{3,})(?:\s*\(\d+\))?\s*$")

# Vanilla backup folder / archive stem pattern (e.g. 원본, original, backup, 原版备份)
VANILLA_BACKUP_RE = re.compile(
    r"^(?:원본|original|backup|백업|원본파일|원본백업|原版备份|原版文件|原版|vanilla(?:\s*backup)?)(?:[\s_\-\(\)\d]*)$",
    re.IGNORECASE,
)

# Location suffixes commonly appended to NPC names in Stardew Event XNBs (e.g. SebastianRoom)
EVENT_LOCATION_SUFFIX_RE = re.compile(
    r"(?:room|house|trailer|tent|shop|cabin|clinic|tower|shed|farm|lab|saloon|smith)$",
    re.IGNORECASE,
)

# Keyword tables for loose PNG/file fallback (checked after exact vanilla lookup)
CLOTHING_KEYWORDS = (
    "헤어", "머리", "바지", "상의", "하의", "베일", "원피스", "치마", "모자",
    "의상", "복장", "신발", "액세서리", "안경", "가발", "망토", "드레스", "귀걸이",
    "发型", "头发", "服装", "衣服", "帽子", "裤子", "上衣", "下装", "头纱", "裙子", "服饰",
    "衬衫", "衬衣", "外套", "毛衣", "连衣裙", "短裙", "长裙", "女装", "男装", "鞋", "饰品",
    "hairstyle", "hairstyles", "shirts", "shirt", "pants", "pant", "hats", "hat",
    "fashion", "outfit", "dress", "veil", "clothing", "clothes",
)
MERGE_SHEET_KEYWORDS = ("병합용", "병합", "合并用", "合并", "merge")
FARMER_BODY_KEYWORDS = (
    "farmer_base", "farmer_girl_base", "skincolors", "skincolor",
    "体型", "身材", "肤色", "체형", "피부색",
)
BABY_TODDLER_KEYWORDS = (
    "baby_dark", "toddler_dark", "toddler_girl", "toddler",
    "宝宝", "婴儿", "幼儿", "아기",
)
BABY_WORD_RE = re.compile(r"(?<![a-z])(?:baby|toddler)(?:_dark|_girl|_girl_dark)?(?![a-z])|宝宝|婴儿|幼儿|아기", re.I)
FARMER_BODY_WORD_RE = re.compile(
    r"farmer_(?:girl_)?base(?:_bald)?|skincolors?|(?<![a-z])(?:body|skin)(?![a-z])|体型|身材|肤色|체형",
    re.I,
)
FISH_SPECIFIC_RE = re.compile(
    r"鱼类|钓鱼|水产|물고기|생선|(?<![a-z])fish(?:es|ing)?(?![a-z])|鱼",
    re.I,
)
FURNITURE_KEYWORDS = (
    "가구", "벽지", "인테리어", "러그", "카펫", "바닥재",
    "家具", "壁纸", "地毯", "内饰", "装潢", "室内",
    "furniture", "wallpaper", "walls_and_floors", "farmhouse_tiles", "rug",
)
CRAFTABLES_KEYWORDS = (
    "공예", "크래프트", "허수아비", "피뢰침", "상자", "울타리", "가로등", "우체통",
    "工艺品", "稻草人", "避雷针", "酿酒桶", "箱子", "路灯", "栅栏", "邮箱", "运输箱",
    "craftable", "craftables", "bigcraftable", "scarecrow", "fence", "lamp", "chest", "keg", "mailbox",
)
PLANTS_TREES_KEYWORDS = (
    "나무", "그루터기", "잔디", "수풀", "꽃", "작물", "식물",
    "植物", "树木", "树桩", "果树", "野草", "灌木", "花草", "草地", "作物美化",
    "tree", "trees", "fruittree", "stump", "grass", "bush", "bushes", "crops", "hoedirt", "wildtrees",
)
TOOLS_WEAPONS_KEYWORDS = (
    "도구", "무기", "검", "물뿌리개", "낚시대",
    "工具", "武器", "剑", "水壶", "镰刀", "斧头", "镐子", "鱼竿",
    "tools", "tool", "weapons", "weapon", "sword", "scythe", "watering",
)
OBJECTS_FISH_KEYWORDS = (
    "springobjects", "objects_2", "projectiles", "bobbers",
    "통발", "물고기", "생선", "낚시",
    "蟹笼", "物品图标", "矿石", "鱼类", "钓鱼", "fish",
)
CROPS_RECIPES_KEYWORDS = (
    "crop", "crops", "fruittree", "fruit tree", "recipe", "recipes", "cooking", "food",
    "flower tea", "flowertea", "tea", "drink", "dessert", "bakery", "cafe", "candy", "cake",
    "wine", "coffee", "artisan", "producer", "machine",
    "食谱", "料理", "作物", "果树", "花茶", "甜点", "饮品", "加工", "植物",
    "레시피", "요리", "작물", "꽃차", "디저트", "음료", "식물", "과일", "빵", "케이크",
)
# Built-in Stardew prerequisite frameworks / library UniqueIDs & names
FRAMEWORK_MOD_KEYWORDS = (
    "contentpatcher", "content patcher", "jsonassets", "json assets",
    "alternativetextures", "alternative textures", "fashionsense", "fashion sense",
    "producerframeworkmod", "producer framework", "spacecore", "space core",
    "genericmodconfigmenu", "generic mod config menu", "gmcm",
    "farmtypemanager", "farm type manager", "mailframeworkmod", "mail framework",
    "customcompanions", "custom companions", "expandedpreconditionsutility",
    "shoptileframework", "shop tile framework", "contentpatcheranimations",
    "extramaplayers", "extra map layers", "solidfoundations", "solid foundations",
    "calcifer", "pytk", "tmxl", "tmxloader", "customnpcexclusions", "customnpcfixes",
    "saat", "bushbloommod", "unlockablebundles", "itemextensions", "aerocore",
    "stardewhack", "errorhandler", "consolecommands", "savebackup",
)
# Built-in Stardew utility / gameplay-helper C# mods
UTILITY_MOD_KEYWORDS = (
    "happyhomedesigner", "happy home designer", "noclip", "cjbcheatsmenu", "cjbitemspawner",
    "lookupanything", "automate", "uiinfosuite", "tractormod", "chestsanywhere",
    "timespeed", "npcmaplocations", "datalayers", "biggerbackpack", "movementspeed",
    "wearmorerings", "skullcavernelevator", "skipfishingminigame", "betterjunimos",
    "fastanimations", "convenientinventory", "betterchests", "todew", "to-dew",
    "eventlookup", "visiblefish", "horseoverhaul", "friendsforever", "destroyablebushes",
    "passablecrops", "autogate", "betterranching", "gifttastehelper", "experiencebars",
    "wintergrass", "zoomlevel", "walkthrough",
)
# Major expansion / large NPC pack identifiers
MAJOR_EXPANSION_KEYWORDS = (
    "stardew valley expanded", "stardewvalleyexpanded",
    "ridgeside village", "ridgesidevillage",
    "east scarp", "eastscarp",
    "seven deadly sins", "sevendeadlysins",
    "sunberry village", "sunberryvillage",
    "visit mount vapius", "mountvapius",
    "downtown zuzu", "passerby cemetery", "lunna astray",
    "adventurer's guild expanded", "cape stardew", "baldur's village",
)
# Stardew 1.6 Data/Characters field names that must NEVER be mistaken for brand-new NPC IDs
CHARACTER_DATA_FIELDS = {
    "canberomanced", "friendsandfamily", "appearance", "home", "displayname",
    "gender", "age", "manner", "socialanxiety", "optimism", "birthseason",
    "birthday", "homeregion", "language", "introductions", "spawnifmissing",
    "cancommentonpurchasedshopitems", "cangreetnearbycharacters", "canreceivegifts",
    "cansocialize", "cangotofestivals", "winterstarparticipant", "winterstargifts",
    "unlockconditions", "customfields", "size", "breather", "shadow", "shakes",
    "kissingsound", "calendartype", "texturename", "spouseroom", "spousepatio",
    "spousewandering", "dumpsterdiveemote", "dumpsterdivefriendshippenalty",
    "itemdeliverychances", "perfection", "endslideshow", "loveinterest",
    "revealinjournal", "canvisitisland", "socialtab", "excludes",
    "previouslocationname", "sprite", "portrait", "dialogue", "schedule",
}
FRAMEWORK_PREFIX_RE = re.compile(
    r"^(?:\s*[\[\(【](?:cp|ja|pfm|ftm|at|fs|stf|mfm|tmx|tmxl|c#|dll|cc|sf|saat|bmm|sp|dga|smapi)[\]\)】]\s*)+",
    re.IGNORECASE,
)
BUILDING_KEYWORDS = (
    "건물", "농장", "농가", "온실", "외양간", "닭장", "헛간", "오두막", "탑", "마구간",
    "建筑", "农舍", "温室", "畜棚", "鸡舍", "树屋",
    "building", "buildings", "farmhouse", "greenhouse", "barn", "coop", "shed", "cabin", "obelisk",
)
MAP_TERRAIN_KEYWORDS = (
    "맵", "지도", "지형", "타일", "길",
    "地图", "地形", "地面", "路径", "矿洞",
    "terrain", "tilesheet", "outdoors", "paths", "tbin", "tmx",
)
UI_KEYWORDS = (
    "인터페이스", "커서", "폰트", "메뉴", "아이콘", "툴바",
    "界面", "光标", "字体", "图标",
    "interface", "cursors", "loosesprites", "hud", "toolbar", "font", "ui_", "_ui",
)
ANIMAL_MONSTER_KEYWORDS = (
    "동물", "펫", "고양이", "강아지", "말", "닭", "소", "돼지", "양", "오리", "토끼",
    "몬스터", "슬라임", "골렘", "게", "박쥐",
    "动物", "宠物", "猫", "狗", "马", "怪物", "史莱姆", "傀儡", "螃蟹",
    "animal", "animals", "pet", "cat", "dog", "horse", "monster", "monsters", "slime", "golem", "crab",
)
DIALOGUE_KEYWORDS = (
    "대사", "이벤트", "결혼대사", "번역", "한글패치", "대화", "일정",
    "对话", "剧情", "事件", "汉化", "台词",
    "dialogue", "dialog", "event", "events", "schedule", "festival", "marriage",
)

# Preview / documentation / promo images that must NEVER be treated as custom NPC portraits
PREVIEW_DOC_KEYWORDS = (
    "preview", "describe", "readme", "thumb", "thumbnail", "banner", "cover",
    "screenshot", "sample", "example", "showcase", "credit", "credits",
    "notice", "guide", "manual",
    "前置模组", "前置", "博客地址", "效果图", "预览图", "预览", "说明", "简介", "教程", "截图", "封面",
    "미리보기", "설명", "안내", "썸네일", "예시",
)

# CamelCase / token-aware UI filename detector (e.g. ChooseGameMenuBG, TitleMenu, Cursors, ButtonIcon)
UI_CAMEL_RE = re.compile(
    r"(?:^|[_\-\s])(?:bg|ui|hud|menu|button|btn|icon|icons|cursor|cursors|panel|toolbar|billboard|titlemenu)(?:$|[_\-\s\d])"
    r"|(?:MenuBG|GameMenu|TitleMenu|LetterBG|DialogBox|Cursor|Toolbar|Button|Icon|UI)(?:$|[A-Z_\-\d])"
)

# Mod-group context detectors (Nexus IDs & folder/filename keywords)
SDS_GROUP_RE = re.compile(
    r"(?<!\d)15100(?!\d)|seven\s*deadly\s*sins|sevendeadlysins|(?<![a-z])sds(?![a-z])|七宗罪",
    re.IGNORECASE,
)
RSV_GROUP_RE = re.compile(
    r"ridgeside|(?<![a-z])rsv(?![a-z])|里奇赛德",
    re.IGNORECASE,
)
EAST_SCARP_GROUP_RE = re.compile(
    r"east\s*scarp|eastscarp|东斯卡普",
    re.IGNORECASE,
)

# Characters that exist in SDS too, but must stay Vanilla (Sandy) / SVE (Isaac) globally
SDS_SHARED_NAME_IDS = {"sandy", "isaac"}


def _detect_mod_group_from_text(text: str) -> Optional[str]:
    if not text:
        return None
    if SDS_GROUP_RE.search(text):
        return "七宗罪(SDS)"
    if RSV_GROUP_RE.search(text):
        return "里奇赛德村"
    if EAST_SCARP_GROUP_RE.search(text):
        return "东斯卡普"
    return None


def _apply_sds_context_if_needed(npc: Optional[NpcInfo], ctx_text: str) -> Optional[NpcInfo]:
    """Keep Vanilla Sandy & SVE Isaac intact globally; only re-group to 七宗罪(SDS) when path hits SDS markers."""
    if npc and npc.canonical_id.lower() in SDS_SHARED_NAME_IDS and SDS_GROUP_RE.search(ctx_text or ""):
        return NpcInfo(canonical_id=npc.canonical_id, zh_name=npc.zh_name, group="七宗罪(SDS)")
    return npc


# Typical keys inside Stardew Dialogue / Event JSON files
DIALOGUE_JSON_KEYS = {
    "introduction", "mon", "tue", "wed", "thu", "fri", "sat", "sun",
    "resort_entering", "resort_leaving", "resort", "spring_1", "summer_1",
    "fall_1", "winter_1", "acceptbirthdaygift_positive", "acceptbirthdaygift_negative",
    "danceacceptance", "dancerejection", "divorced", "breakup", "rainy_day_0",
    "indoor_day_0", "outdoor_0", "good_0", "neutral_0", "bad_0",
}


@dataclass
class _CollectedUnit:
    unit_kind: str  # "mod_folder" | "loose_file" | "archive_mod" | "archive_file"
    source_path: Path
    effective_path: Path
    source_root: Path
    post_id: Optional[str]
    from_unknown_number: bool
    folder_trail: list[str]
    archive_origin: Optional[str] = None
    archive_rel_path: Optional[str] = None
    source_group_label: str = ""
    bundle_submods: list[Path] = field(default_factory=list)


def _is_post_id_folder(name: str) -> Optional[str]:
    m = POST_ID_RE.match(name or "")
    return m.group(1) if m else None


def _is_atomic_mod_dir(d: Path) -> bool:
    """Detect any complete Mod folder (CP / AT / FS / JA / SMAPI DLL) so it is NEVER split into loose files."""
    try:
        children = {p.name.lower(): p for p in d.iterdir()}
    except OSError:
        return False

    if "manifest.json" in children and children["manifest.json"].is_file():
        return True
    if "texture.json" in children and children["texture.json"].is_file():
        return True
    # Fashion Sense pack root (even without manifest)
    for fs_file in ("hair.json", "hat.json", "shirt.json", "pants.json", "accessory.json", "sleeves.json"):
        if fs_file in children and children[fs_file].is_file():
            return True
    # Content Patcher folder with content.json + typical mod structure (e.g. [CP] looking for love)
    if "content.json" in children and children["content.json"].is_file():
        has_mod_companion = any(
            k in children
            for k in ("assets", "images", "i18n", "data", "include", "dialogue", "schedules", "maps", "config.json")
        ) or any(p.is_dir() for p in children.values())
        if has_mod_companion:
            return True
    # SMAPI C# DLL mod folder (even if manifest.json is missing/corrupted or lacks .deps.json)
    has_dll = any(name.endswith(".dll") and p.is_file() for name, p in children.items())
    if has_dll:
        # Only treat as atomic single DLL mod if it doesn't also wrap multiple sub-mod folders
        sub_mod_cnt = sum(
            1 for p in children.values()
            if p.is_dir() and ((p / "manifest.json").is_file() or (p / "content.json").is_file())
        )
        if sub_mod_cnt == 0:
            return True
    return False


def _normalize_bundle_core_name(raw_name: str) -> str:
    """Strip framework tags like [JA]/[PFM]/[CP] and version suffixes to compare module core names."""
    s = normalize_fullwidth(raw_name or "").strip()
    s = FRAMEWORK_PREFIX_RE.sub("", s).strip()
    s = re.sub(r"^(?:[\[\(【][^\]\)】]{1,12}[\]\)】]\s*)+", "", s).strip()
    s = re.sub(r"[\s_\-\.]+(?:v?\d+(?:\.\d+)*|mod|pack|cp|ja|pfm|ftm|at|fs|dll|code|assets)$", "", s, flags=re.I)
    s = re.sub(r"[\s_\-\.]+", "", s).lower()
    return s


def _quick_framework_tag(mod_dir: Path, manifest: dict) -> str:
    cpf = manifest.get("ContentPackFor")
    cpf_uid = str(cpf.get("UniqueID") or "").strip().lower() if isinstance(cpf, dict) else ""
    entry_dll = str(manifest.get("EntryDll") or "").strip()
    name_low = mod_dir.name.lower()
    if "jsonassets" in cpf_uid or "[ja]" in name_low:
        return "JA"
    if "producerframework" in cpf_uid or "[pfm]" in name_low or (mod_dir / "ProducerRules.json").is_file():
        return "PFM"
    if "fashionsense" in cpf_uid or "[fs]" in name_low:
        return "FS"
    if "alternativetextures" in cpf_uid or "[at]" in name_low or (mod_dir / "texture.json").is_file():
        return "AT"
    if "farmtypemanager" in cpf_uid or "[ftm]" in name_low:
        return "FTM"
    if "mailframework" in cpf_uid or "[mfm]" in name_low:
        return "MFM"
    if "shoptileframework" in cpf_uid or "[stf]" in name_low:
        return "STF"
    if "customcompanions" in cpf_uid or "[cc]" in name_low:
        return "CC"
    if "contentpatcher" in cpf_uid or "[cp]" in name_low or (mod_dir / "content.json").is_file():
        return "CP"
    if entry_dll or any(p.suffix.lower() == ".dll" for p in mod_dir.iterdir() if p.is_file()):
        return "DLL"
    return "SMAPI"


def _detect_multi_module_bundle(current_dir: Path) -> Optional[list[Path]]:
    """
    Detect if `current_dir` (non-source-root or archive root) is ONE multi-module bundle mod
    (e.g. flower tea with [JA]+[PFM], or Seven Deadly Sins with [CP]+DLL).
    Returns list of sub-mod Paths if it's a single bundle, else None.
    """
    try:
        entries = list(current_dir.iterdir())
    except OSError:
        return None

    mod_subdirs: list[Path] = []
    other_subdirs: list[Path] = []
    loose_non_doc_files: list[Path] = []
    has_root_dll = False

    for entry in entries:
        name = entry.name
        low = name.lower()
        if name.startswith(".") or low in ("__macosx", "node_modules"):
            continue
        if entry.is_dir():
            if _is_atomic_mod_dir(entry):
                mod_subdirs.append(entry)
            else:
                other_subdirs.append(entry)
        elif entry.is_file():
            ext = entry.suffix.lower()
            if ext == ".dll":
                has_root_dll = True
                loose_non_doc_files.append(entry)
                continue
            if low in IGNORED_LOOSE_NAMES or ext in IGNORED_LOOSE_EXTS:
                continue
            if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp") and any(k in low for k in PREVIEW_DOC_KEYWORDS):
                continue
            loose_non_doc_files.append(entry)

    # Case 0: Outer folder directly contains 1+ sub-mod dirs AND a companion .dll at root (e.g. SDS 1.6)
    if has_root_dll and 1 <= len(mod_subdirs) <= 8 and len(other_subdirs) <= 1:
        return sorted(mod_subdirs, key=lambda p: p.name.lower())

    # Standard multi-module bundle: 2..8 sub-mods, minimal unrelated loose files/subdirs
    if not (2 <= len(mod_subdirs) <= 8):
        return None
    if len(loose_non_doc_files) > 3:
        return None
    # Allow at most 1-2 doc/optional/preview non-mod subdirs
    non_doc_other = [
        d for d in other_subdirs
        if not any(k in d.name.lower() for k in ("doc", "preview", "readme", "optional", "image", "extra", "说明", "预览"))
    ]
    if non_doc_other:
        return None

    # Parse sub-mod manifests tolerantly
    uids: set[str] = set()
    refs: set[str] = set()
    authors: list[str] = []
    core_names: list[str] = []
    fw_tags: list[str] = []

    for sm in mod_subdirs:
        m = _load_manifest_tolerant(sm / "manifest.json") if (sm / "manifest.json").is_file() else {}
        uid = str(m.get("UniqueID") or "").strip().lower()
        if uid:
            uids.add(uid)
        cpf = m.get("ContentPackFor")
        if isinstance(cpf, dict) and cpf.get("UniqueID"):
            refs.add(str(cpf["UniqueID"]).strip().lower())
        for dep in m.get("Dependencies") or []:
            if isinstance(dep, dict) and dep.get("UniqueID"):
                refs.add(str(dep["UniqueID"]).strip().lower())
            elif isinstance(dep, str) and dep.strip():
                refs.add(dep.strip().lower())
        auth = str(m.get("Author") or "").strip().lower()
        authors.append(auth)
        core_names.append(_normalize_bundle_core_name(sm.name))
        fw_tags.append(_quick_framework_tag(sm, m))

    # Condition A: Dependency or ContentPackFor links between sub-mods
    if uids & refs:
        return sorted(mod_subdirs, key=lambda p: p.name.lower())

    # Condition B1: High core-name similarity across all sub-mods (e.g. [JA]Flower tea MOD & [PFM]Flower tea MOD)
    valid_cores = [c for c in core_names if len(c) >= 3]
    if len(valid_cores) == len(mod_subdirs):
        base = valid_cores[0]
        all_similar = True
        for c in valid_cores[1:]:
            if base in c or c in base:
                continue
            if SequenceMatcher(None, base, c).ratio() < 0.72:
                all_similar = False
                break
        if all_similar:
            return sorted(mod_subdirs, key=lambda p: p.name.lower())

    # Condition B2: Same non-empty Author AND complementary frameworks (e.g. JA+PFM, CP+DLL, CP+FTM)
    non_empty_authors = {a for a in authors if a}
    if len(non_empty_authors) == 1 and len(authors) == len(mod_subdirs) and all(authors):
        if len(set(fw_tags)) >= 2:
            return sorted(mod_subdirs, key=lambda p: p.name.lower())

    return None


def _load_json5_safe(path: Path) -> Optional[dict]:
    raw = None
    for enc in ("utf-8-sig", "utf-8", "cp949", "gb18030"):
        try:
            raw = path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return None
    if raw is None:
        try:
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return None

    # Strip stray ASCII control characters (except \t, \r, \n) that break json5 in some Korean/Chinese manifests
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", raw)

    try:
        data = json5.loads(cleaned)
        return data if isinstance(data, dict) else None
    except Exception:
        pass
    # SMAPI Newtonsoft.Json allows unquoted integer object keys like `11: "매그너스"`
    try:
        patched = re.sub(r'([\{,\r\n]\s*)(\d+)(\s*:)', r'\1"\2"\3', cleaned)
        data = json5.loads(patched)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _load_manifest_tolerant(path: Path) -> dict:
    """Parse manifest.json with JSON5 + regex fallback so minor author syntax errors never break Mod detection."""
    data = _load_json5_safe(path)
    if data:
        return data
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    out: dict = {}
    for field_name in ("Name", "Author", "Description", "UniqueID", "EntryDll"):
        m = re.search(rf'"{field_name}"\s*:\s*"([^"]*)"', raw, re.IGNORECASE)
        if m:
            out[field_name] = m.group(1)
    m_cpf = re.search(r'"ContentPackFor"\s*:\s*\{[^}]*"UniqueID"\s*:\s*"([^"]*)"', raw, re.IGNORECASE | re.DOTALL)
    if m_cpf:
        out["ContentPackFor"] = {"UniqueID": m_cpf.group(1)}
    m_deps = re.search(r'"Dependencies"\s*:\s*\[(.*?)\]', raw, re.IGNORECASE | re.DOTALL)
    if m_deps:
        dep_uids = re.findall(r'"UniqueID"\s*:\s*"([^"]*)"', m_deps.group(1), re.IGNORECASE)
        if dep_uids:
            out["Dependencies"] = [{"UniqueID": u} for u in dep_uids]
    return out


def _hash_image_bytes(src_png: Path) -> str:
    """Compute a path-independent content hash strictly from image file bytes."""
    h = hashlib.sha1()
    with open(src_png, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def _make_thumbnail(src_png: Path, thumb_dir: Path, max_size: tuple[int, int] = (180, 180)) -> tuple[Optional[Path], Optional[Path]]:
    """
    Create content-hashed WebP preview thumbnail(s) in thumb_dir.
    - Keyed strictly by image byte content (never temp/source path) -> 100% deduplicated & zero rewrite on re-scan!
    - Small images (max side <= 256px): save ONLY 1 lossless WebP (_thumb.webp) and reuse for full preview.
    - Large images (max side > 256px): _thumb.webp (<=180px, q=80) + _full.webp (<=960px, q=82).
    """
    if not src_png or not src_png.is_file():
        return None, None
    thumb_dir.mkdir(parents=True, exist_ok=True)
    try:
        key = _hash_image_bytes(src_png)
    except OSError:
        return None, None

    thumb_path = thumb_dir / f"{key}_thumb.webp"
    full_path = thumb_dir / f"{key}_full.webp"

    # Zero-write fast cache hit: if already on disk, skip Pillow decode & skip disk write!
    if thumb_path.is_file():
        return thumb_path, (full_path if full_path.is_file() else thumb_path)

    try:
        with Image.open(src_png) as img:
            img = img.convert("RGBA")
            w, h = img.size
            max_dim = max(w, h)

            # Small pixel-art images (<= 256px): single crisp lossless WebP reused for both card & lightbox
            if max_dim <= 256:
                preview = img.copy()
                if max_dim < 128:
                    scale = max(1, min(3, max_size[0] // max(1, max_dim)))
                    if scale > 1:
                        preview = preview.resize((w * scale, h * scale), Image.Resampling.NEAREST)
                elif max_dim > max_size[0]:
                    preview.thumbnail(max_size, Image.Resampling.NEAREST)
                preview.save(thumb_path, format="WEBP", lossless=True, method=4)
                return thumb_path, thumb_path

            # Large / HD images (> 256px): full preview capped at 960px WebP (q=82)
            full_img = img.copy()
            full_img.thumbnail(
                (960, 960),
                Image.Resampling.NEAREST if max_dim <= 512 else Image.Resampling.LANCZOS,
            )
            full_img.save(full_path, format="WEBP", quality=82, method=4)

            # Smart top crop for super-tall sprite/portrait strips so faces stay clear in card preview
            preview = img.copy()
            if h > w * 3.2 and w <= 128:
                crop_h = min(h, int(w * 2.5))
                preview = img.crop((0, 0, w, crop_h))
            elif h > w * 2.8 and w >= 256:
                crop_h = min(h, int(w * 2.0))
                preview = img.crop((0, 0, w, crop_h))

            pw, ph = preview.size
            is_pixel_strip = w <= 128
            if max(pw, ph) < 128:
                scale = max(1, min(3, max_size[0] // max(1, max(pw, ph))))
                if scale > 1:
                    preview = preview.resize((pw * scale, ph * scale), Image.Resampling.NEAREST)
            else:
                preview.thumbnail(
                    max_size,
                    Image.Resampling.NEAREST if is_pixel_strip else Image.Resampling.LANCZOS,
                )

            if is_pixel_strip:
                preview.save(thumb_path, format="WEBP", lossless=True, method=4)
            else:
                preview.save(thumb_path, format="WEBP", quality=80, method=4)
        return thumb_path, full_path
    except Exception:
        return None, None


def _pick_representative_png(mod_dir: Path) -> Optional[Path]:
    """Pick the best visual PNG inside a complete Mod folder for its HTML thumbnail."""
    pngs = sorted(p for p in mod_dir.rglob("*.png") if p.is_file())
    if not pngs:
        return None

    def score(p: Path) -> tuple[int, int]:
        low = p.name.lower()
        s = 0
        if "portrait" in low:
            s += 50
        elif "house" in low or "spring" in low or "preview" in low or "icon" in low:
            s += 40
        elif "sprite" in low:
            s += 30
        elif "hat" in low or "hair" in low or "furniture" in low or "craft" in low:
            s += 25
        # Prefer medium-sized files over tiny 1KB masks
        sz = p.stat().st_size
        if sz > 3000:
            s += 10
        return (s, sz)

    pngs.sort(key=score, reverse=True)
    return pngs[0]


class ModClassifier:
    """Orchestrates multi-source scanning, extraction, XNB unpacking, 3-tier classification, and translation."""

    def __init__(
        self,
        vanilla_dir: Optional[Path] = None,
        alias_file: Optional[Path] = None,
        game_mods_dir: Optional[Path] = None,
        enable_translation: bool = True,
    ) -> None:
        self.vanilla = VanillaIndex(vanilla_dir)
        self.npcs = NpcRegistry(alias_file) if alias_file else NpcRegistry()
        self.learned_custom_npcs_count = 0
        if game_mods_dir and Path(game_mods_dir).is_dir():
            self.learned_custom_npcs_count = self.npcs.learn_from_mods_dir(Path(game_mods_dir))
        self.translator = KoreanTranslator(enabled=enable_translation)

    def scan(
        self,
        sources: list[Path],
        thumb_dir: Path,
        work_dir: Optional[Path] = None,
    ) -> ScanReport:
        """Scan one or more source directories (Dry-Run, read-only on sources)."""
        resolved_sources = [Path(s).resolve() for s in sources if Path(s).exists()]
        warnings: list[str] = []
        units: list[_CollectedUnit] = []
        archives_extracted = 0

        temp_ctx = None
        if work_dir is None:
            temp_ctx = tempfile.TemporaryDirectory(prefix="sdv_sorter_")
            work_root = Path(temp_ctx.name)
        else:
            work_root = Path(work_dir)
            work_root.mkdir(parents=True, exist_ok=True)

        extract_root = work_root / "extracted"
        xnb_out_root = work_root / "xnb_unpacked"

        try:
            # 1. Collect all atomic mods, loose files, and extracted archive contents
            for src in resolved_sources:
                if src.is_file():
                    self._collect_single_file(
                        src, src.parent, None, False, [], None, None, extract_root, units, warnings
                    )
                else:
                    cnt = self._walk_dir(
                        current_dir=src,
                        source_root=src,
                        post_id=None,
                        from_unknown_number=False,
                        folder_trail=[],
                        archive_origin=None,
                        archive_root=None,
                        extract_root=extract_root,
                        units=units,
                        warnings=warnings,
                    )
                    archives_extracted += cnt

            # 2. Batch unpack all .xnb files in ONE offline Node.js call
            all_xnbs = [
                u.effective_path
                for u in units
                if u.unit_kind in ("loose_file", "archive_file")
                and u.effective_path.suffix.lower() == ".xnb"
            ]
            xnb_results: dict[Path, XnbUnpackResult] = {}
            if all_xnbs:
                xnb_results = unpack_xnb_batch(all_xnbs, xnb_out_root)
            xnb_ok_count = sum(1 for r in xnb_results.values() if r.ok)

            # 3. Classify each unit
            items: list[ClassifiedItem] = []
            for idx, u in enumerate(units, start=1):
                item_id = f"item_{idx:04d}"
                if u.bundle_submods:
                    item = self._classify_bundle_folder(item_id, u, thumb_dir)
                elif u.unit_kind in ("mod_folder", "archive_mod"):
                    item = self._classify_mod_folder(item_id, u, thumb_dir)
                else:
                    item = self._classify_loose_file(item_id, u, xnb_results.get(u.effective_path), thumb_dir)
                items.append(item)

            # 4. Exact duplicate detection (by SHA-256 content hash)
            dup_count = self._mark_duplicates(items)

            # 5. Batch translate Korean display names / notes via tools/sub_agent.py
            ko_candidates: list[str] = []
            for it in items:
                if it.ko_note_source and contains_hangul(it.ko_note_source):
                    ko_candidates.append(it.ko_note_source)
            ko_map = self.translator.translate_batch(ko_candidates)
            for it in items:
                if it.ko_note_source and it.ko_note_source in ko_map:
                    it.zh_translation = ko_map[it.ko_note_source]

            # 6. Compute summary stats
            stats: dict[str, int] = {cat: 0 for cat in Category.ALL_ORDER}
            for it in items:
                stats[it.category] = stats.get(it.category, 0) + 1

            return ScanReport(
                sources=resolved_sources,
                items=items,
                warnings=warnings,
                stats_by_category=stats,
                duplicate_count=dup_count,
                unknown_number_count=sum(1 for it in items if it.from_unknown_number),
                mojibake_fixed_count=sum(1 for it in items if it.mojibake_restored_from),
                xnb_unpacked_count=xnb_ok_count,
                archives_extracted_count=archives_extracted,
            )
        finally:
            if temp_ctx is not None:
                temp_ctx.cleanup()

    # ------------------------------------------------------------------
    # Directory & Archive Collection
    # ------------------------------------------------------------------

    def _walk_dir(
        self,
        current_dir: Path,
        source_root: Path,
        post_id: Optional[str],
        from_unknown_number: bool,
        folder_trail: list[str],
        archive_origin: Optional[str],
        archive_root: Optional[Path],
        extract_root: Path,
        units: list[_CollectedUnit],
        warnings: list[str],
    ) -> int:
        archives_count = 0

        # Check if current_dir is an atomic mod folder (even if user passed a single mod directly as source_root)
        if _is_atomic_mod_dir(current_dir):
            units.append(
                _CollectedUnit(
                    unit_kind="archive_mod" if archive_origin else "mod_folder",
                    source_path=current_dir if not archive_origin else source_root,
                    effective_path=current_dir,
                    source_root=source_root,
                    post_id=post_id,
                    from_unknown_number=from_unknown_number,
                    folder_trail=list(folder_trail),
                    archive_origin=archive_origin,
                    archive_rel_path=(
                        current_dir.relative_to(archive_root).as_posix()
                        if archive_root and current_dir != archive_root
                        else None
                    ),
                    source_group_label=self._build_group_label(
                        folder_trail,
                        post_id,
                        archive_origin=archive_origin,
                        archive_rel_path=(
                            current_dir.relative_to(archive_root).as_posix()
                            if archive_root and current_dir != archive_root
                            else None
                        ),
                    ),
                )
            )
            return 0

        # Check if current_dir is a multi-module bundle mod (never merge a top-level user source root)
        if current_dir != source_root or archive_root is not None:
            bundle_submods = _detect_multi_module_bundle(current_dir)
            if bundle_submods:
                rel_in_arch = (
                    current_dir.relative_to(archive_root).as_posix()
                    if archive_root and current_dir != archive_root
                    else None
                )
                units.append(
                    _CollectedUnit(
                        unit_kind="archive_mod" if archive_origin else "mod_folder",
                        source_path=current_dir if not archive_origin else source_root,
                        effective_path=current_dir,
                        source_root=source_root,
                        post_id=post_id,
                        from_unknown_number=from_unknown_number,
                        folder_trail=list(folder_trail),
                        archive_origin=archive_origin,
                        archive_rel_path=rel_in_arch,
                        source_group_label=self._build_group_label(
                            folder_trail,
                            post_id,
                            archive_origin=archive_origin,
                            archive_rel_path=rel_in_arch,
                        ),
                        bundle_submods=bundle_submods,
                    )
                )
                return 0

        try:
            entries = sorted(current_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as exc:
            warnings.append(f"无法读取目录 {current_dir}: {exc}")
            return 0

        for entry in entries:
            if entry.is_dir():
                name = entry.name
                if name.startswith(".") or name.lower() in ("__macosx", "node_modules") or name == "_xlgwymod_重复隔离区":
                    continue

                pid = _is_post_id_folder(name)
                if pid is not None:
                    # Pure post-ID folder: peel it, record innermost post_id, do NOT add to NPC trail!
                    archives_count += self._walk_dir(
                        current_dir=entry,
                        source_root=source_root,
                        post_id=pid,
                        from_unknown_number=True,
                        folder_trail=list(folder_trail),
                        archive_origin=archive_origin,
                        archive_root=archive_root,
                        extract_root=extract_root,
                        units=units,
                        warnings=warnings,
                    )
                else:
                    # Check if folder name is a meta bucket like "unknwon_numbers" / "unknown_numbers"
                    is_unk_bucket = name.lower().replace("-", "_") in ("unknown_numbers", "unknwon_numbers")
                    next_trail = list(folder_trail) if is_unk_bucket else [*folder_trail, name]
                    archives_count += self._walk_dir(
                        current_dir=entry,
                        source_root=source_root,
                        post_id=post_id,
                        from_unknown_number=from_unknown_number or is_unk_bucket,
                        folder_trail=next_trail,
                        archive_origin=archive_origin,
                        archive_root=archive_root,
                        extract_root=extract_root,
                        units=units,
                        warnings=warnings,
                    )
            elif entry.is_file():
                archives_count += self._collect_single_file(
                    entry,
                    source_root,
                    post_id,
                    from_unknown_number,
                    folder_trail,
                    archive_origin,
                    archive_root,
                    extract_root,
                    units,
                    warnings,
                )

        return archives_count

    def _collect_single_file(
        self,
        file_path: Path,
        source_root: Path,
        post_id: Optional[str],
        from_unknown_number: bool,
        folder_trail: list[str],
        archive_origin: Optional[str],
        archive_root: Optional[Path],
        extract_root: Path,
        units: list[_CollectedUnit],
        warnings: list[str],
    ) -> int:
        ext = file_path.suffix.lower()
        name_low = file_path.name.lower()

        if name_low in IGNORED_LOOSE_NAMES or ext in IGNORED_LOOSE_EXTS:
            return 0

        if ext in ARCHIVE_EXTS:
            # Extract archive into isolated temp dir: extract_root/<hash>/<clean_stem>
            # Keeping hash as parent folder ensures mod_dir.name NEVER gets polluted with a 12-char hash prefix!
            arch_hash = hashlib.sha1(str(file_path).encode("utf-8", errors="replace")).hexdigest()[:12]
            clean_stem = sanitize_filename(file_path.stem)[:80] or "archive"
            dest = extract_root / arch_hash / clean_stem
            ok, err = extract_archive_recursive(file_path, dest)
            if not ok:
                warnings.append(f"解压失败 {file_path}: {err}")
                units.append(
                    _CollectedUnit(
                        unit_kind="loose_file",
                        source_path=file_path,
                        effective_path=file_path,
                        source_root=source_root,
                        post_id=post_id,
                        from_unknown_number=from_unknown_number,
                        folder_trail=list(folder_trail),
                        archive_origin=archive_origin,
                        source_group_label=self._build_group_label(folder_trail, post_id),
                    )
                )
                return 0

            arch_label = file_path.name if not archive_origin else f"{archive_origin} -> {file_path.name}"
            # Walk extracted directory; pass file_path as source_root so source_path tracks the archive file
            sub_trail = [*folder_trail, file_path.stem]
            self._walk_dir(
                current_dir=dest,
                source_root=file_path,
                post_id=post_id,
                from_unknown_number=from_unknown_number,
                folder_trail=sub_trail,
                archive_origin=arch_label,
                archive_root=dest,
                extract_root=extract_root,
                units=units,
                warnings=warnings,
            )
            return 1

        # Regular loose file (.xnb, .png, .json, .tbin, etc.)
        arch_rel = file_path.relative_to(archive_root).as_posix() if archive_root else None
        units.append(
            _CollectedUnit(
                unit_kind="archive_file" if archive_origin else "loose_file",
                source_path=file_path if not archive_origin else source_root,
                effective_path=file_path,
                source_root=source_root,
                post_id=post_id,
                from_unknown_number=from_unknown_number,
                folder_trail=list(folder_trail),
                archive_origin=archive_origin,
                archive_rel_path=arch_rel,
                source_group_label=self._build_group_label(
                    folder_trail,
                    post_id,
                    archive_origin=archive_origin,
                    archive_rel_path=arch_rel,
                ),
            )
        )
        return 0

    def _build_group_label(
        self,
        folder_trail: list[str],
        post_id: Optional[str],
        archive_origin: Optional[str] = None,
        archive_rel_path: Optional[str] = None,
    ) -> str:
        """Build a clean per-source subfolder path, keeping archive wrapper + internal subdirs intact."""
        if archive_origin:
            outer_arch_name = archive_origin.split(" -> ")[0].strip()
            arch_stem = Path(outer_arch_name).stem
            fixed_stem, _ = try_fix_korean_mojibake(arch_stem)
            outer_label = fixed_stem
            if post_id and post_id not in outer_label:
                outer_label = f"{outer_label}_[{post_id}]"

            inner_parts: list[str] = []
            if archive_rel_path:
                rel_parent = Path(archive_rel_path).parent.as_posix()
                if rel_parent and rel_parent != ".":
                    raw_parts = [p for p in rel_parent.split("/") if p]
                    # Avoid duplicating the archive stem if archive has a single identically named top folder
                    if raw_parts and raw_parts[0].strip().lower() == fixed_stem.strip().lower():
                        raw_parts = raw_parts[1:]
                    inner_parts = raw_parts

            return "/".join([outer_label, *inner_parts]) if inner_parts else outer_label

        # Non-archive folder path
        cleaned = [f for f in folder_trail if f not in ("肖像美化", "行走图美化", "人物美化")]
        if not cleaned:
            return f"[{post_id}]" if post_id else "散装文件"

        last = cleaned[-1]
        # Handle format subfolders like .../艾米丽性转行走455824/png -> keep parent/format
        if last.lower() in ("png", "xnb", "hd", "assets", "images") and len(cleaned) >= 2:
            head, tail = cleaned[-2], last
            fixed_head, _ = try_fix_korean_mojibake(head)
            if post_id and post_id not in fixed_head:
                fixed_head = f"{fixed_head}_[{post_id}]"
            return f"{fixed_head}/{tail}"

        # Handle 1-digit index folders like 哈维/1/哈维 or 艾米丽/1
        if len(cleaned) >= 2 and is_pure_number_folder(cleaned[-2]):
            label = f"{cleaned[-2]}_{last}"
        else:
            label = last

        fixed, _ = try_fix_korean_mojibake(label)
        label = fixed
        if post_id and post_id not in label:
            label = f"{label}_[{post_id}]"
        return label

    # ------------------------------------------------------------------
    # Tier 1: Atomic Modern Mod Classification
    # ------------------------------------------------------------------

    def _classify_single_mod_core(
        self,
        mod_dir: Path,
        fixed_name: str,
        manifest: dict,
    ) -> tuple[str, str, str, str, Optional[NpcInfo], list[str]]:
        """
        Core classifier for one atomic mod directory.
        Returns (framework, category, confidence, reason, npc_info, extra_tags).
        """
        manifest_name = str(manifest.get("Name") or "").strip()
        manifest_desc = str(manifest.get("Description") or "").strip()
        unique_id = str(manifest.get("UniqueID") or "").strip()
        entry_dll = str(manifest.get("EntryDll") or "").strip()
        cpf = manifest.get("ContentPackFor")
        cpf_uid = str(cpf.get("UniqueID") or "").strip() if isinstance(cpf, dict) else ""
        cpf_low = cpf_uid.lower()

        has_dll = bool(entry_dll) or any(p.suffix.lower() == ".dll" for p in mod_dir.iterdir() if p.is_file())
        meta_low = f"{unique_id} {manifest_name} {fixed_name} {manifest_desc}".lower()
        id_name_low = f"{unique_id} {manifest_name} {fixed_name}".lower()
        id_name_compact = re.sub(r"[\s_\-\.]+", "", id_name_low)

        # 0. Prerequisite Framework / Core API library (01_前置与框架)
        # Note: a ContentPack FOR a framework is NOT the framework itself!
        if not cpf_uid:
            if any(k in id_name_low or k.replace(" ", "") in id_name_compact for k in FRAMEWORK_MOD_KEYWORDS):
                fw_label = "SMAPI(框架)" if has_dll else "框架"
                return fw_label, Category.FRAMEWORK, "high", f"命中内置前置框架词典（UniqueID={unique_id or fixed_name}）", None, []
            if has_dll and re.search(r"(?:framework|api|library|toolkit|preconditions|core)(?:\b|$)", f"{unique_id} {manifest_name}", re.I):
                if not any(k in id_name_low or k.replace(" ", "") in id_name_compact for k in MAJOR_EXPANSION_KEYWORDS):
                    return "SMAPI(框架)", Category.FRAMEWORK, "high", f"含 EntryDll 的纯前置/API 框架库（{entry_dll or unique_id}）", None, []

        # 0b. Major Expansion / Large NPC Pack (04_新增内容与玩法/02_新增NPC与大型扩展)
        if any(k in id_name_low or k.replace(" ", "") in id_name_compact for k in MAJOR_EXPANSION_KEYWORDS):
            # Only if it's not a tiny single-NPC portrait/sprite/dialogue replacer for an expansion
            if has_dll or not (
                any(k in fixed_name.lower() for k in ("portrait", "sprite", "肖像", "立绘", "行走", "초상화", "도트", "대사", "对话"))
            ):
                fw_tag = _quick_framework_tag(mod_dir, manifest)
                return fw_tag, Category.CUSTOM_NPC_MOD, "high", f"大型扩展/新增NPC模组（{manifest_name or fixed_name}）", None, []

        # 1. Fashion Sense -> 03_美化外观/03_农夫服饰与发型
        if "fashionsense" in cpf_low or any(
            (mod_dir / f).is_file() for f in ("hair.json", "hat.json", "shirt.json", "pants.json", "accessory.json")
        ):
            return "FS", Category.CLOTHING_FS, "high", f"Fashion Sense 服饰模组（ContentPackFor={cpf_uid or 'FS JSON'}）", None, []

        # 2. Alternative Textures -> 03_美化外观/*
        if "alternativetextures" in cpf_low or (mod_dir / "texture.json").is_file():
            cat, conf, reason, tags = self._classify_at_mod(mod_dir)
            return "AT", cat, conf, reason, None, tags

        # 3. Producer Framework Mod ([PFM]) -> 04_新增内容与玩法/01_作物食谱与物品
        if "producerframework" in cpf_low or "[pfm]" in fixed_name.lower() or (mod_dir / "ProducerRules.json").is_file():
            return "PFM", Category.CROPS_RECIPES, "high", f"ProducerFrameworkMod 加工/食谱扩展（ContentPackFor={cpf_uid or 'PFM'}）", None, []

        # 4. Json Assets ([JA]) -> 作物食谱物品 / 服饰 / 家具
        if "jsonassets" in cpf_low or "[ja]" in fixed_name.lower() or self._looks_like_ja_mod(mod_dir):
            cat, conf, reason, tags = self._classify_ja_mod(mod_dir, manifest_name or fixed_name, manifest_desc)
            return "JA", cat, conf, reason, None, tags

        # 5. Content Patcher ([CP])
        if "contentpatcher" in cpf_low or (mod_dir / "content.json").is_file():
            cat, conf, reason, npc_info, tags = self._classify_cp_mod(
                mod_dir, manifest_name or fixed_name, manifest_desc, fixed_name
            )
            return "CP", cat, conf, reason, npc_info, tags

        # 6. Other known ContentPack frameworks (FTM / MFM / STF / CC)
        if "farmtypemanager" in cpf_low or "[ftm]" in fixed_name.lower():
            return "FTM", Category.CROPS_RECIPES, "high", f"FarmTypeManager 采集/怪物/物品生成包（{cpf_uid or 'FTM'}）", None, []
        if "mailframework" in cpf_low or "[mfm]" in fixed_name.lower():
            return "MFM", Category.DIALOGUE_EVENTS, "high", f"MailFrameworkMod 信件/剧情扩展（{cpf_uid or 'MFM'}）", None, []
        if "shoptileframework" in cpf_low or "[stf]" in fixed_name.lower():
            return "STF", Category.CROPS_RECIPES, "high", f"ShopTileFramework 商店/物品扩展（{cpf_uid or 'STF'}）", None, []
        if "customcompanions" in cpf_low or "[cc]" in fixed_name.lower():
            return "CC", Category.ANIMALS_PETS_MONSTERS, "high", f"CustomCompanions 随从/宠物扩展（{cpf_uid or 'CC'}）", None, []

        # 7. C# Utility / Gameplay Helper Mods (02_功能与辅助)
        if any(k in id_name_low or k.replace(" ", "") in id_name_compact for k in UTILITY_MOD_KEYWORDS):
            fw_label = "SMAPI(DLL)" if has_dll else "SMAPI"
            return fw_label, Category.UTILITY, "high", f"命中内置功能/辅助 Mod 词典（{manifest_name or fixed_name}）", None, []

        if has_dll:
            return "SMAPI(DLL)", Category.UTILITY, "high", f"含 EntryDll 的 C# 功能/辅助模组（{entry_dll or fixed_name}，已整包保留）", None, []

        # 8. Fallback for other manifest-only packs
        fw_label = cpf_uid.split(".")[-1] if cpf_uid else "SMAPI"
        if any(k in meta_low for k in DIALOGUE_KEYWORDS):
            return fw_label, Category.DIALOGUE_EVENTS, "medium", f"SMAPI 模组描述命中对话/事件关键词（{fw_label}，整包保留）", None, []
        if any(k in meta_low for k in CROPS_RECIPES_KEYWORDS):
            return fw_label, Category.CROPS_RECIPES, "medium", f"SMAPI 模组描述命中作物/食谱/物品关键词（{fw_label}，整包保留）", None, []
        return fw_label, Category.NEEDS_REVIEW, "low", f"未明确归类的 SMAPI 模组（{fw_label}，已整包保留不拆散）", None, []

    def _classify_bundle_folder(
        self,
        item_id: str,
        unit: _CollectedUnit,
        thumb_dir: Path,
    ) -> ClassifiedItem:
        """Classify a multi-module bundle mod (e.g. flower tea [JA]+[PFM], SDS [CP]+DLL) as ONE intact item."""
        bundle_dir = unit.effective_path
        orig_folder_name = bundle_dir.name
        fixed_name, was_mojibake = try_fix_korean_mojibake(orig_folder_name)
        mojibake_from = orig_folder_name if was_mojibake else None

        sub_results: list[tuple[str, str, str, str, Optional[NpcInfo], list[str], dict]] = []
        fw_order: list[str] = []
        authors: list[str] = []
        names: list[str] = []

        # Check if bundle root itself has a companion DLL alongside sub-mods
        has_root_dll = any(p.is_file() and p.suffix.lower() == ".dll" for p in bundle_dir.iterdir())

        for sm in unit.bundle_submods:
            m = _load_manifest_tolerant(sm / "manifest.json") if (sm / "manifest.json").is_file() else {}
            sm_fixed, _ = try_fix_korean_mojibake(sm.name)
            fw, cat, conf, reason, npc_info, tags = self._classify_single_mod_core(sm, sm_fixed, m)
            sub_results.append((fw, cat, conf, reason, npc_info, tags, m))
            short_fw = "DLL" if fw.startswith("SMAPI(DLL)") else fw
            if short_fw not in fw_order:
                fw_order.append(short_fw)
            if m.get("Author"):
                authors.append(str(m["Author"]).strip())
            if m.get("Name"):
                names.append(str(m["Name"]).strip())

        if has_root_dll and "DLL" not in fw_order:
            fw_order.append("DLL")

        mod_count = len(unit.bundle_submods) + (1 if has_root_dll else 0)
        framework_badge = f"套装({mod_count}模块): {' + '.join(fw_order)}"
        sub_cats = [r[1] for r in sub_results]
        sub_cat_set = set(sub_cats)
        sub_npcs = [r[4] for r in sub_results if r[4] is not None]
        npc_info: Optional[NpcInfo] = sub_npcs[0] if len({n.canonical_id.lower() for n in sub_npcs}) == 1 else None

        bundle_meta = f"{fixed_name} {' '.join(names)} {' '.join(unit.folder_trail)}".lower()
        bundle_compact = re.sub(r"[\s_\-\.]+", "", bundle_meta)

        # Decide bundle category by core content
        extra_tags: list[str] = []
        if Category.CUSTOM_NPC_MOD in sub_cat_set or any(
            k in bundle_meta or k.replace(" ", "") in bundle_compact for k in MAJOR_EXPANSION_KEYWORDS
        ):
            category = Category.CUSTOM_NPC_MOD
            confidence = "high"
            reason = f"多模块套装（{' + '.join(fw_order)}，共 {mod_count} 模块），核心为新增 NPC / 大型扩展，整套保留不拆分"
        elif Category.CROPS_RECIPES in sub_cat_set or ({"JA", "PFM"} <= set(fw_order)):
            category = Category.CROPS_RECIPES
            confidence = "high"
            reason = f"多模块套装（{' + '.join(fw_order)}，共 {mod_count} 模块），含作物/食谱/物品与加工扩展，整套保留不拆分"
            npc_info = None
        elif sub_cat_set and sub_cat_set <= {Category.DIALOGUE_EVENTS}:
            category = Category.DIALOGUE_EVENTS
            confidence = "high"
            reason = f"多模块套装（{' + '.join(fw_order)}，共 {mod_count} 模块），核心为对话与剧情扩展，整套保留不拆分"
        elif sub_cat_set and sub_cat_set <= Category.COSMETIC_CATS:
            if len(sub_cat_set) == 1:
                category = next(iter(sub_cat_set))
                confidence = "high"
                reason = f"多模块纯美化套装（{' + '.join(fw_order)}，共 {mod_count} 模块），整套保留不拆分"
            else:
                category = Category.MIXED_PACK
                confidence = "high"
                extra_tags = [Category.SHORT_TAG[c] for c in Category.ALL_ORDER if c in sub_cat_set]
                reason = f"多模块跨类美化套装（{' + '.join(fw_order)}；{', '.join(extra_tags)}），整套保留不拆分"
                npc_info = None
        elif sub_cat_set and sub_cat_set <= {Category.FRAMEWORK}:
            category = Category.FRAMEWORK
            confidence = "high"
            reason = f"多模块前置框架套装（{' + '.join(fw_order)}），整套保留不拆分"
            npc_info = None
        elif Category.UTILITY in sub_cat_set:
            category = Category.UTILITY
            confidence = "high"
            reason = f"多模块功能/辅助套装（{' + '.join(fw_order)}），整套保留不拆分"
            npc_info = None
        else:
            non_rev = [c for c in sub_cats if c != Category.NEEDS_REVIEW]
            category = non_rev[0] if non_rev else Category.NEEDS_REVIEW
            confidence = "medium" if non_rev else "low"
            reason = f"多模块套装（{' + '.join(fw_order)}，共 {mod_count} 模块），整套保留不拆分"

        wrapper_ko = None
        for ancestor in reversed(unit.folder_trail):
            if ancestor != orig_folder_name and contains_hangul(ancestor):
                wrapper_ko = ancestor
                break
        ko_source = fixed_name if contains_hangul(fixed_name) else (wrapper_ko or None)

        content_hash, file_count, total_bytes = sha256_directory(bundle_dir)
        rep_png = _pick_representative_png(bundle_dir)
        thumb_path, full_path = _make_thumbnail(rep_png, thumb_dir) if rep_png else (None, None)
        img_size = read_png_dimensions(rep_png) if rep_png else None

        out_folder_name = sanitize_filename(fixed_name)
        if unit.post_id and unit.post_id not in out_folder_name:
            out_folder_name = f"{out_folder_name}_[{unit.post_id}]"
        proposed_rel = self._build_mod_rel_path(
            category, npc_info, out_folder_name, ctx_text=f"{bundle_meta} {reason}"
        )

        return ClassifiedItem(
            item_id=item_id,
            item_kind=unit.unit_kind,
            source_path=unit.source_path,
            effective_path=bundle_dir,
            display_name=fixed_name,
            original_name=orig_folder_name,
            category=category,
            confidence=confidence,
            reason=reason,
            proposed_rel_path=proposed_rel,
            npc=npc_info,
            source_post_id=unit.post_id,
            from_unknown_number=unit.from_unknown_number,
            mojibake_restored_from=mojibake_from,
            archive_origin=unit.archive_origin,
            mod_framework=framework_badge,
            mod_manifest_name=names[0] if names else None,
            mod_author=authors[0] if authors else None,
            ko_note_source=ko_source,
            image_size=img_size,
            thumbnail_path=thumb_path,
            preview_full_path=full_path,
            content_hash=content_hash,
            file_count=file_count,
            size_bytes=total_bytes,
            extra_tags=extra_tags,
        )

    def _classify_mod_folder(
        self,
        item_id: str,
        unit: _CollectedUnit,
        thumb_dir: Path,
    ) -> ClassifiedItem:
        mod_dir = unit.effective_path
        orig_folder_name = mod_dir.name
        fixed_name, was_mojibake = try_fix_korean_mojibake(orig_folder_name)
        mojibake_from = orig_folder_name if was_mojibake else None

        manifest = _load_manifest_tolerant(mod_dir / "manifest.json") if (mod_dir / "manifest.json").is_file() else {}
        manifest = manifest or {}
        manifest_name = str(manifest.get("Name") or "").strip() or None
        manifest_author = str(manifest.get("Author") or "").strip() or None

        # Choose clean display name
        display_name = fixed_name
        if was_mojibake and manifest_name and manifest_name.lower() != fixed_name.lower():
            display_name = f"{fixed_name} ({manifest_name})"

        wrapper_ko = None
        for ancestor in reversed(unit.folder_trail):
            if ancestor != orig_folder_name and contains_hangul(ancestor):
                wrapper_ko = ancestor
                break

        ko_source = None
        if contains_hangul(fixed_name):
            ko_source = fixed_name
        elif wrapper_ko:
            ko_source = wrapper_ko
        elif manifest_name and contains_hangul(manifest_name):
            ko_source = manifest_name

        content_hash, file_count, total_bytes = sha256_directory(mod_dir)
        rep_png = _pick_representative_png(mod_dir)
        thumb_path, full_path = _make_thumbnail(rep_png, thumb_dir) if rep_png else (None, None)
        img_size = read_png_dimensions(rep_png) if rep_png else None

        framework, category, confidence, reason, npc_info, extra_tags = self._classify_single_mod_core(
            mod_dir, fixed_name, manifest
        )

        # Build proposed destination folder name (never split mod folder!)
        out_folder_name = sanitize_filename(fixed_name)
        if unit.post_id and unit.post_id not in out_folder_name:
            out_folder_name = f"{out_folder_name}_[{unit.post_id}]"
        if category == Category.MIXED_PACK and extra_tags:
            tag_prefix = "[" + "+".join(extra_tags[:4]) + "] "
            if not out_folder_name.startswith("["):
                out_folder_name = tag_prefix + out_folder_name

        mod_ctx = f"{manifest_name or ''} {manifest.get('Description') or ''} {' '.join(unit.folder_trail)} {reason}"
        proposed_rel = self._build_mod_rel_path(category, npc_info, out_folder_name, ctx_text=mod_ctx)

        return ClassifiedItem(
            item_id=item_id,
            item_kind=unit.unit_kind,
            source_path=unit.source_path,
            effective_path=mod_dir,
            display_name=display_name,
            original_name=orig_folder_name,
            category=category,
            confidence=confidence,
            reason=reason,
            proposed_rel_path=proposed_rel,
            npc=npc_info,
            source_post_id=unit.post_id,
            from_unknown_number=unit.from_unknown_number,
            mojibake_restored_from=mojibake_from,
            archive_origin=unit.archive_origin,
            mod_framework=framework,
            mod_manifest_name=manifest_name,
            mod_author=manifest_author,
            ko_note_source=ko_source,
            image_size=img_size,
            thumbnail_path=thumb_path,
            preview_full_path=full_path,
            content_hash=content_hash,
            file_count=file_count,
            size_bytes=total_bytes,
            extra_tags=extra_tags,
        )

    def _looks_like_ja_mod(self, mod_dir: Path) -> bool:
        ja_dirs = {"objects", "bigcraftables", "hats", "shirts", "pants", "crops", "fruittrees", "weapons", "boots", "tailoring"}
        try:
            sub_names = {p.name.lower() for p in mod_dir.iterdir() if p.is_dir()}
            return bool(sub_names & ja_dirs)
        except OSError:
            return False

    def _classify_ja_mod(self, mod_dir: Path, mod_name: str, mod_desc: str) -> tuple[str, str, str, list[str]]:
        """Classify JsonAssets ([JA]) packs: crops/objects/recipes -> 04/01, clothing -> 03/03, furniture -> 03/04."""
        try:
            sub_names = {p.name.lower() for p in mod_dir.iterdir() if p.is_dir()}
        except OSError:
            sub_names = set()

        ja_cats: set[str] = set()
        hits: list[str] = []
        if sub_names & {"shirts", "hats", "pants", "boots", "clothing", "tailoring"}:
            ja_cats.add(Category.CLOTHING_FS)
            hits.extend(sorted(sub_names & {"shirts", "hats", "pants", "boots", "clothing", "tailoring"}))
        if sub_names & {"objects", "bigcraftables", "crops", "fruittrees", "weapons", "fence", "cooking"}:
            ja_cats.add(Category.CROPS_RECIPES)
            hits.extend(sorted(sub_names & {"objects", "bigcraftables", "crops", "fruittrees", "weapons", "fence", "cooking"}))
        if sub_names & {"furniture"}:
            ja_cats.add(Category.FURNITURE_CRAFTABLES)
            hits.append("furniture")

        meta_low = f"{mod_name} {mod_desc}".lower()
        if not ja_cats:
            if any(k in meta_low for k in CROPS_RECIPES_KEYWORDS):
                ja_cats.add(Category.CROPS_RECIPES)
                hits.append("作物/食谱/物品关键词")
            elif any(k in meta_low for k in CLOTHING_KEYWORDS):
                ja_cats.add(Category.CLOTHING_FS)
                hits.append("服饰关键词")
            elif any(k in meta_low for k in FURNITURE_KEYWORDS):
                ja_cats.add(Category.FURNITURE_CRAFTABLES)
                hits.append("家具/装饰关键词")

        if Category.CROPS_RECIPES in ja_cats:
            return Category.CROPS_RECIPES, "high", f"JsonAssets ([JA]) 作物/食谱/物品模组（命中：{', '.join(hits[:4])}）", []
        if len(ja_cats) == 1:
            cat = next(iter(ja_cats))
            return cat, "high", f"JsonAssets ([JA]) 模组（命中目录/特征：{', '.join(hits[:4])}）", []
        if len(ja_cats) > 1:
            tags = [Category.SHORT_TAG[c] for c in Category.ALL_ORDER if c in ja_cats]
            return Category.MIXED_PACK, "high", f"JsonAssets 跨多类美化模组（{', '.join(tags)}）", tags
        return Category.CROPS_RECIPES, "medium", "JsonAssets ([JA]) 物品模组（默认归入作物食谱与物品）", []

    def _classify_at_mod(self, mod_dir: Path) -> tuple[str, str, str, list[str]]:
        at_cats: set[str] = set()
        types_seen: list[str] = []
        for tf in mod_dir.rglob("texture.json"):
            data = _load_json5_safe(tf)
            if not data:
                continue
            t = str(data.get("Type") or "").strip().lower()
            if not t:
                continue
            types_seen.append(t)
            if t in ("furniture", "flooring", "wallpaper"):
                at_cats.add(Category.FURNITURE_INTERIOR)
            elif t in ("craftable", "bigcraftable"):
                at_cats.add(Category.CRAFTABLES_FACILITIES)
            elif t in ("tree", "fruittree", "grass", "crop", "bush", "giantcrop"):
                at_cats.add(Category.PLANTS_TREES_CROPS)
            elif t in ("building", "farmhouse"):
                at_cats.add(Category.BUILDINGS_FARM)
            elif t in ("artifact", "object"):
                at_cats.add(Category.OBJECTS_FISH)
            elif t in ("character", "animal", "pet", "horse", "monster"):
                at_cats.add(Category.ANIMALS_PETS_MONSTERS)
            elif t in ("hat", "shirt", "pants"):
                at_cats.add(Category.CLOTHING_FS)

        if len(at_cats) == 1:
            cat = next(iter(at_cats))
            return cat, "high", f"Alternative Textures 模组（Type={', '.join(sorted(set(types_seen)))}）", []
        if len(at_cats) > 1:
            tags = [Category.SHORT_TAG[c] for c in Category.ALL_ORDER if c in at_cats]
            return Category.MIXED_PACK, "high", f"AT 跨多类模组（{', '.join(tags)}）", tags
        return Category.NEEDS_REVIEW, "low", "AT 模组未找到有效 texture.json Type", []

    def _collect_cp_changes(self, mod_dir: Path, json_path: Path, visited: set[Path], depth: int = 0) -> list[dict]:
        """Recursively load Changes from content.json and any Included JSON files."""
        if depth > 4 or not json_path.is_file():
            return []
        rp = json_path.resolve()
        if rp in visited:
            return []
        visited.add(rp)

        data = _load_json5_safe(json_path)
        if not data:
            return []

        changes = data.get("Changes")
        if not isinstance(changes, list):
            return []

        out: list[dict] = []
        for ch in changes:
            if not isinstance(ch, dict):
                continue
            action = str(ch.get("Action") or "").strip().lower()
            if action == "include":
                from_file = str(ch.get("FromFile") or "").strip()
                for part in from_file.split(","):
                    part = part.strip()
                    if not part or "{{" in part:
                        # Still record the include itself for heuristic inspection if templated
                        out.append(ch)
                        continue
                    inc_path = mod_dir / part
                    if inc_path.is_file():
                        out.extend(self._collect_cp_changes(mod_dir, inc_path, visited, depth + 1))
                    else:
                        out.append(ch)
            else:
                out.append(ch)
        return out

    def _classify_cp_mod(
        self,
        mod_dir: Path,
        mod_name: str,
        mod_desc: str,
        folder_name: str,
    ) -> tuple[str, str, str, Optional[NpcInfo], list[str]]:
        content_path = mod_dir / "content.json"
        changes = self._collect_cp_changes(mod_dir, content_path, set())

        if not changes:
            return Category.NEEDS_REVIEW, "low", "CP 模组 content.json 未解析到 Changes", None, []

        cat_counts: dict[str, int] = {}
        npc_candidates: list[NpcInfo] = []
        seen_npc_ids: set[str] = set()
        added_custom_npcs: list[NpcInfo] = []
        targets_sample: list[str] = []
        cp_ctx_text = f"{mod_name} {folder_name} {mod_desc}"
        cp_inferred_grp = _detect_mod_group_from_text(cp_ctx_text) or "自制NPC"
        has_any_png = any(mod_dir.rglob("*.png"))

        for ch in changes:
            action = str(ch.get("Action") or "").strip().lower()
            raw_target = str(ch.get("Target") or "").strip()
            from_file_low = str(ch.get("FromFile") or "").strip().lower()
            target_field = ch.get("TargetField")
            has_target_field = isinstance(target_field, list) and len(target_field) > 0

            if not raw_target:
                # Templated Include like assets/Dialogue/{{...}}.json
                if any(k in from_file_low for k in ("dialogue", "event", "schedule", "festival")):
                    cat_counts[Category.DIALOGUE_EVENTS] = cat_counts.get(Category.DIALOGUE_EVENTS, 0) + 1
                continue

            for target in raw_target.split(","):
                target = target.strip()
                if not target:
                    continue
                if len(targets_sample) < 6 and target not in targets_sample:
                    targets_sample.append(target)

                norm_t = target.replace("\\", "/").lower()
                # Check if this CP mod ADDS a brand-new custom NPC (never confuse TargetField edits on existing NPCs!)
                if action == "editdata" and norm_t in ("data/npcdispositions", "data/characters"):
                    if has_target_field:
                        first_tf = str(target_field[0]).strip()
                        known_tf = _apply_sds_context_if_needed(self.npcs.match_exact(first_tf), cp_ctx_text)
                        if known_tf and known_tf.canonical_id.lower() not in seen_npc_ids:
                            seen_npc_ids.add(known_tf.canonical_id.lower())
                            npc_candidates.append(known_tf)
                    else:
                        entries = ch.get("Entries")
                        if isinstance(entries, dict):
                            for npc_id, val in entries.items():
                                cid = str(npc_id).strip()
                                if not cid or "{{" in cid or cid.lower() in CHARACTER_DATA_FIELDS:
                                    continue
                                known = _apply_sds_context_if_needed(self.npcs.match_exact(cid), cp_ctx_text)
                                if not known:
                                    is_full_npc_def = False
                                    zh_hint = ""
                                    if isinstance(val, str) and val.count("/") >= 9:
                                        is_full_npc_def = True
                                        parts = val.split("/")
                                        if len(parts) >= 12:
                                            zh_hint = parts[11].strip()
                                    elif isinstance(val, dict):
                                        val_keys = {str(k).lower() for k in val.keys()}
                                        if len(val_keys & {"displayname", "gender", "age", "home", "homeregion", "birthseason", "manner"}) >= 2:
                                            is_full_npc_def = True
                                            dn = str(val.get("DisplayName") or "").strip()
                                            if dn and "{{" not in dn:
                                                zh_hint = dn
                                    if is_full_npc_def:
                                        custom = self.npcs.make_custom_npc(cid, zh_hint)
                                        if custom:
                                            added_custom_npcs.append(custom)
                                else:
                                    if known.canonical_id.lower() not in seen_npc_ids:
                                        seen_npc_ids.add(known.canonical_id.lower())
                                        npc_candidates.append(known)

                cat, npc_cand = classify_asset_path(target)
                # Bug 3 fix: EditData or JSON FromFile targeting Characters/* is dialogue/schedule/data, NEVER a sprite PNG!
                if cat in (Category.SPRITE, Category.PORTRAIT) and (action == "editdata" or from_file_low.endswith(".json")):
                    cat = Category.DIALOGUE_EVENTS
                if cat:
                    cat_counts[cat] = cat_counts.get(cat, 0) + 1
                if npc_cand and "{{" not in npc_cand:
                    npc = _apply_sds_context_if_needed(
                        self.npcs.match_exact(npc_cand), cp_ctx_text
                    ) or self.npcs.make_custom_npc(npc_cand, group=cp_inferred_grp)
                    if npc and npc.canonical_id.lower() not in seen_npc_ids:
                        seen_npc_ids.add(npc.canonical_id.lower())
                        npc_candidates.append(npc)

        # Decision 1: Complete Brand-New Custom NPC Mod (adds custom NPC definition + portraits/sprites + dialogue)
        if added_custom_npcs and (
            Category.PORTRAIT in cat_counts or Category.SPRITE in cat_counts
        ):
            primary_npc = added_custom_npcs[0]
            return (
                Category.CUSTOM_NPC_MOD,
                "high",
                f"新增自制 NPC 完整模组（添加角色 {primary_npc.canonical_id}，含立绘/行走/对话数据）",
                primary_npc,
                [],
            )

        # Decision 1b: CP 1.6 Crops / Recipes / Objects / Machines Content Pack
        if Category.CROPS_RECIPES in cat_counts:
            return (
                Category.CROPS_RECIPES,
                "high",
                f"CP 作物/食谱/物品内容扩展（Targets: {', '.join(targets_sample[:3])}）",
                None,
                [],
            )

        # Separate visual categories vs Dialogue/Event metadata
        visual_cats = {c for c in cat_counts if c in Category.COSMETIC_CATS}
        dialogue_cnt = cat_counts.get(Category.DIALOGUE_EVENTS, 0)
        visual_cnt = sum(cat_counts[c] for c in visual_cats)
        name_and_desc = f"{mod_name} {folder_name} {mod_desc}".lower()

        # Bug 3 safety net: if CP mod has ZERO .png files anywhere inside, it cannot be a visual Portrait/Sprite mod!
        if not has_any_png and dialogue_cnt > 0:
            visual_cats = set()
            visual_cnt = 0

        # Decision 2: Pure Dialogue/Event Mod (or Dialogue/Romance mod with minor supporting map/character patches)
        if dialogue_cnt > 0 and not visual_cats:
            if len(npc_candidates) == 1:
                npc_pick = npc_candidates[0]
            elif len(npc_candidates) == 0:
                in_name = self.npcs.find_all_in_text(folder_name)
                npc_pick = in_name[0] if len(in_name) == 1 else None
            else:
                npc_pick = None
            return (
                Category.DIALOGUE_EVENTS,
                "high",
                f"CP 对话/剧情/可攻略扩展（Targets: {', '.join(targets_sample[:3])}）",
                npc_pick,
                [],
            )
        if (
            dialogue_cnt >= 3
            and visual_cats == {Category.MAPS_TERRAIN}
            and visual_cnt <= 2
            and any(k in name_and_desc for k in DIALOGUE_KEYWORDS)
        ):
            if len(npc_candidates) == 1:
                npc_pick = npc_candidates[0]
            else:
                in_name = self.npcs.find_all_in_text(folder_name)
                npc_pick = in_name[0] if len(in_name) == 1 else None
            return (
                Category.DIALOGUE_EVENTS,
                "high",
                f"CP 角色对话扩展模组（含 {dialogue_cnt} 项对话/事件补丁及少量配套地图触发）",
                npc_pick,
                [],
            )

        # Decision 3: Single Visual Category
        if len(visual_cats) == 1:
            cat = next(iter(visual_cats))
            npc_pick = None
            if cat in Category.CHAR_CATS:
                if len(npc_candidates) == 1:
                    npc_pick = npc_candidates[0]
                elif not npc_candidates:
                    npc_pick = self.npcs.match_in_text(folder_name)
            return (
                cat,
                "high",
                f"CP 美化模组（Targets: {', '.join(targets_sample[:3])}）",
                npc_pick,
                [],
            )

        # Decision 4: Multiple Visual Categories (including Portrait+Sprite combo) -> 03_美化外观/09_综合美化包
        if len(visual_cats) >= 2:
            tags = [Category.SHORT_TAG[c] for c in Category.ALL_ORDER if c in visual_cats]
            return (
                Category.MIXED_PACK,
                "high",
                f"CP 综合美化包（{', '.join(tags)}；Targets: {', '.join(targets_sample[:4])}）",
                None,
                tags,
            )

        return Category.NEEDS_REVIEW, "low", f"CP 模组 Targets 未能映射到明确大类（{targets_sample[:3]}）", None, []

    def _build_mod_rel_path(
        self,
        category: str,
        npc: Optional[NpcInfo],
        out_folder_name: str,
        ctx_text: str = "",
    ) -> str:
        if category in Category.CHAR_CATS:
            if npc:
                return f"{category}/{npc.group}/{npc.folder_name}/{out_folder_name}"
            return f"{category}/多人合集/{out_folder_name}"
        if category == Category.FARMER_BODY_BABY:
            sub = "宝宝行走图" if BABY_WORD_RE.search(f"{out_folder_name} {ctx_text}") else "农夫体型"
            return f"{category}/{sub}/{out_folder_name}"
        if category == Category.OBJECTS_FISH:
            if FISH_SPECIFIC_RE.search(f"{out_folder_name} {ctx_text}"):
                return f"{category}/鱼类/{out_folder_name}"
            return f"{category}/{out_folder_name}"
        if category == Category.DIALOGUE_EVENTS:
            npc_dir = npc.folder_name if npc else "合集与通用"
            return f"{category}/{npc_dir}/{out_folder_name}"
        return f"{category}/{out_folder_name}"

    def _is_vanilla_backup_unit(self, unit: _CollectedUnit) -> bool:
        """Detect vanilla backup archives/folders like 원본.7z, original/, backup/, 原版备份/."""
        if unit.archive_origin:
            outer_stem = Path(unit.archive_origin.split(" -> ")[0].strip()).stem
            if VANILLA_BACKUP_RE.match(outer_stem):
                return True
        for seg in unit.folder_trail:
            if VANILLA_BACKUP_RE.match(seg.strip()):
                return True
        return False

    def _extract_dialogue_npc(self, stem: str, unit: _CollectedUnit) -> Optional[NpcInfo]:
        """Extract single NPC for 11_对话与剧情 from filename (e.g. SebastianRoom) or archive/folder name."""
        sds_ctx = f"{' '.join(unit.folder_trail)} {unit.archive_origin or ''} {unit.post_id or ''} {stem}"
        cleaned = self.npcs.clean_stem(stem)
        npc = self.npcs.match_exact(cleaned)
        if npc:
            return _apply_sds_context_if_needed(npc, sds_ctx)
        # Strip event location suffix like SebastianRoom -> Sebastian
        loc_stripped = EVENT_LOCATION_SUFFIX_RE.sub("", cleaned).strip(" _-")
        if loc_stripped and loc_stripped != cleaned:
            npc = self.npcs.match_exact(loc_stripped)
            if npc:
                return _apply_sds_context_if_needed(npc, sds_ctx)
        in_fn = self.npcs.find_all_in_text(stem)
        if len(in_fn) == 1:
            return _apply_sds_context_if_needed(in_fn[0], sds_ctx)
        if len(in_fn) > 1:
            return None
        # Fall back to archive name or immediate folder name
        if unit.archive_origin:
            arch_stem = Path(unit.archive_origin.split(" -> ")[0].strip()).stem
            in_arch = self.npcs.find_all_in_text(arch_stem)
            if len(in_arch) == 1:
                return _apply_sds_context_if_needed(in_arch[0], sds_ctx)
            if len(in_arch) > 1:
                return None
        if unit.folder_trail:
            in_fld = self.npcs.find_all_in_text(unit.folder_trail[-1])
            if len(in_fld) == 1:
                return _apply_sds_context_if_needed(in_fld[0], sds_ctx)
        return None

    # ------------------------------------------------------------------
    # Tier 2 & 3: Loose File Classification (XNB / PNG / JSON / TBIN)
    # ------------------------------------------------------------------

    def _classify_loose_file(
        self,
        item_id: str,
        unit: _CollectedUnit,
        xnb_res: Optional[XnbUnpackResult],
        thumb_dir: Path,
    ) -> ClassifiedItem:
        fp = unit.effective_path
        ext = fp.suffix.lower()
        orig_name = fp.name
        fixed_name, was_mojibake = try_fix_korean_mojibake(orig_name)
        mojibake_from = orig_name if was_mojibake else None

        size_bytes = fp.stat().st_size if fp.is_file() else 0
        content_hash = sha256_file(fp) if fp.is_file() else None

        # Collect Korean text for optional translation note
        ko_parts: list[str] = []
        if contains_hangul(fixed_name):
            ko_parts.append(Path(fixed_name).stem)
        elif unit.archive_origin:
            arch_stem = Path(unit.archive_origin.split(" -> ")[0].strip()).stem
            if contains_hangul(arch_stem):
                ko_parts.append(arch_stem)
        elif unit.source_group_label and contains_hangul(unit.source_group_label):
            ko_parts.append(unit.source_group_label.split("/")[0])
        ko_source = ko_parts[0] if ko_parts else None

        category = Category.NEEDS_REVIEW
        confidence = "low"
        reason = "无法高置信度判定，交由人工确认"
        npc_info: Optional[NpcInfo] = None
        framework = ext.lstrip(".").upper() or "FILE"
        img_size: Optional[tuple[int, int]] = None
        thumb_path: Optional[Path] = None
        full_path: Optional[Path] = None

        # Pre-resolve image path & dimensions (either direct PNG or unpacked XNB PNG)
        image_path: Optional[Path] = None
        if ext == ".png":
            image_path = fp
            img_size = read_png_dimensions(fp)
        elif ext == ".xnb":
            if xnb_res and xnb_res.ok:
                if xnb_res.extension == "tbin":
                    category = Category.MAPS_TERRAIN
                    confidence = "high"
                    reason = "XNB 离线解包出 .tbin 地图文件"
                elif xnb_res.extension == "json":
                    category, confidence, reason, npc_info = self._classify_xnb_json(fp, xnb_res, unit)
                elif xnb_res.extension == "png" and xnb_res.output_file:
                    image_path = xnb_res.output_file
                    img_size = (xnb_res.width, xnb_res.height) if xnb_res.width and xnb_res.height else read_png_dimensions(image_path)
            else:
                err_txt = xnb_res.error if xnb_res else "未执行解包"
                reason = f"XNB 解包失败（{err_txt}）"

        if image_path:
            thumb_path, full_path = _make_thumbnail(image_path, thumb_dir)

        # Priority 0: Explicit vanilla backup archive/folder (e.g. 원본.7z, backup/, 原版备份/)
        if self._is_vanilla_backup_unit(unit):
            category = Category.VANILLA_BACKUP
            confidence = "high"
            reason = "原版备份包/目录（命中 원본 / original / backup 标识），单独归档避免混入美化库"
            npc_info = None

        # Direct .tbin / .tmx map file
        elif ext in (".tbin", ".tmx"):
            category = Category.MAPS_TERRAIN
            confidence = "high"
            reason = f"地图文件（{ext}）"

        # Loose JSON file (e.g. Harvey.ko-KR.json, Marlon(젊은말론).json, content(젊은말론).json)
        elif ext == ".json":
            category, confidence, reason, npc_info = self._classify_loose_json(fp, unit)

        # Image classification (PNG or XNB-unpacked PNG)
        elif image_path is not None and category == Category.NEEDS_REVIEW:
            category, confidence, reason, npc_info = self._classify_image_file(
                fp=fp,
                fixed_stem=Path(fixed_name).stem,
                img_size=img_size,
                unit=unit,
                from_xnb=(ext == ".xnb"),
            )

        # Build proposed destination relative path (respecting A2: keep per-source subfolder under character!)
        proposed_rel = self._build_loose_rel_path(category, npc_info, fixed_name, unit)

        display_name = fixed_name
        if unit.post_id and unit.from_unknown_number:
            display_name = f"[{unit.post_id}] {fixed_name}"

        return ClassifiedItem(
            item_id=item_id,
            item_kind=unit.unit_kind,
            source_path=unit.source_path,
            effective_path=fp,
            display_name=display_name,
            original_name=orig_name,
            category=category,
            confidence=confidence,
            reason=reason,
            proposed_rel_path=proposed_rel,
            npc=npc_info,
            source_post_id=unit.post_id,
            from_unknown_number=unit.from_unknown_number,
            mojibake_restored_from=mojibake_from,
            archive_origin=unit.archive_origin,
            mod_framework=framework,
            ko_note_source=ko_source,
            image_size=img_size,
            thumbnail_path=thumb_path,
            preview_full_path=full_path,
            content_hash=content_hash,
            file_count=1,
            size_bytes=size_bytes,
        )

    def _classify_xnb_json(
        self,
        fp: Path,
        xnb_res: XnbUnpackResult,
        unit: _CollectedUnit,
    ) -> tuple[str, str, str, Optional[NpcInfo]]:
        stem = fp.stem
        keys_low = {k.lower() for k in xnb_res.json_sample_keys}
        npc = self._extract_dialogue_npc(stem, unit)
        is_dialogue_keys = bool(keys_low & DIALOGUE_JSON_KEYS)
        has_locale = bool(re.search(r"\.[a-z]{2}-[a-z]{2}$", stem, re.I))

        # Check internal archive path if available (e.g. Data/Events/SebastianRoom.ko-KR.xnb)
        if unit.archive_rel_path:
            # Look for Stardew path markers inside archive path
            m = re.search(r"(Data|Characters|Strings)/.+", unit.archive_rel_path, re.I)
            if m:
                cat, _ = classify_asset_path(m.group(0))
                if cat:
                    return cat, "high", f"XNB 解包为 JSON 数据，路径命中 {m.group(0)}", npc

        if is_dialogue_keys or has_locale:
            sample_k = ", ".join(xnb_res.json_sample_keys[:3])
            return (
                Category.DIALOGUE_EVENTS,
                "high",
                f"XNB 离线解包为对话/文本 JSON（含键：{sample_k or 'locale文本'}）",
                npc,
            )

        # Event XNBs often have event IDs containing '/' (e.g., "2794460/f Sebastian 1500/...")
        if any("/" in k for k in xnb_res.json_sample_keys):
            return (
                Category.DIALOGUE_EVENTS,
                "high",
                f"XNB 离线解包为剧情事件 JSON（含事件触发条件）",
                npc,
            )

        return (
            Category.DIALOGUE_EVENTS,
            "medium",
            f"XNB 离线解包为文本/配置 JSON（共 {xnb_res.json_key_count or 0} 项）",
            npc,
        )

    def _classify_loose_json(self, fp: Path, unit: _CollectedUnit) -> tuple[str, str, str, Optional[NpcInfo]]:
        data = _load_json5_safe(fp)
        stem = fp.stem
        npc = self._extract_dialogue_npc(stem, unit)

        if data:
            # Check if it's an optional replacement content.json (like content(젊은말론).json)
            if "Changes" in data and isinstance(data.get("Changes"), list):
                targets = [str(c.get("Target") or "") for c in data["Changes"] if isinstance(c, dict)]
                cats = {classify_asset_path(t)[0] for t in targets if t} - {None}
                if cats == {Category.DIALOGUE_EVENTS}:
                    return Category.DIALOGUE_EVENTS, "high", f"可选 CP 对话补丁 JSON（Targets: {', '.join(targets[:2])}）", npc
                if len(cats) == 1:
                    c = next(iter(cats))
                    return c, "high", f"可选 CP 补丁 JSON（Targets: {', '.join(targets[:2])}）", npc

            keys_low = {str(k).lower() for k in list(data.keys())[:30]}
            if (keys_low & DIALOGUE_JSON_KEYS) or re.search(r"\.[a-z]{2}-[a-z]{2}$", stem, re.I):
                return Category.DIALOGUE_EVENTS, "high", "散装角色对话 JSON（含标准对话键）", npc

        if any(k in stem.lower() for k in DIALOGUE_KEYWORDS):
            return Category.DIALOGUE_EVENTS, "medium", "文件名命中对话/剧情关键词", npc

        return Category.NEEDS_REVIEW, "low", "散装 JSON 无法确定用途", npc

    def _classify_image_file(
        self,
        fp: Path,
        fixed_stem: str,
        img_size: Optional[tuple[int, int]],
        unit: _CollectedUnit,
        from_xnb: bool,
    ) -> tuple[str, str, str, Optional[NpcInfo]]:
        prefix = "XNB解包图片" if from_xnb else "散装PNG"
        size_str = f"{img_size[0]}×{img_size[1]}" if img_size else "未知尺寸"
        w, h = img_size if img_size else (None, None)

        stem_norm = normalize_fullwidth(fixed_stem).lower()
        # Use ALL non-generic ancestor folders + archive origin so merge sheets (병합용 / texture_0.png)
        # can borrow category hints from outer folders like "[AT]大白熊家具388147"
        relevant_folders = [
            f for f in unit.folder_trail
            if f not in ("肖像美化", "行走图美化", "人物美化", "png", "xnb", "PNG", "XNB")
        ]
        if unit.archive_origin:
            relevant_folders.append(Path(unit.archive_origin.split(" -> ")[0].strip()).stem)
        folder_hint_text = normalize_fullwidth(" ".join(relevant_folders)).lower()
        sds_ctx_text = f"{folder_hint_text} {unit.post_id or ''} {unit.archive_rel_path or ''} {fixed_stem}"

        # 0. Strict Blacklist: Preview / Readme / Promo / Info images -> 98_原版备份与说明 (NEVER custom NPC!)
        if any(k in stem_norm for k in PREVIEW_DOC_KEYWORDS):
            return Category.VANILLA_BACKUP, "high", f"{prefix}（{size_str}）命中预览/效果图/说明类关键词，归入原版备份与说明", None

        # 0b. Strict Blacklist: UI / Menu / BG / Icon / Button images -> 07_界面UI (NEVER custom NPC!)
        if UI_CAMEL_RE.search(fixed_stem):
            return Category.UI_INTERFACE, "high", f"{prefix}（{size_str}）文件名命中 UI/菜单/背景关键词", None

        # 1. Check archive internal path if it explicitly has Stardew standard asset directories
        if unit.archive_rel_path:
            m = re.search(
                r"(Portraits|Characters/Farmer|Characters/Monsters|Characters|Buildings|Animals|LooseSprites|TileSheets|TerrainFeatures|Maps)/.+",
                unit.archive_rel_path,
                re.I,
            )
            if m:
                cat, npc_cand = classify_asset_path(m.group(0))
                if cat:
                    npc = _apply_sds_context_if_needed(
                        self.npcs.match_exact(npc_cand) if npc_cand else None,
                        sds_ctx_text,
                    )
                    return cat, "high", f"{prefix}（{size_str}），压缩包内路径命中 {m.group(0)}", npc

        # 2. Check exact non-ambiguous vanilla asset match (Monsters, Animals, Farmer clothing, Buildings, TileSheets, LooseSprites)
        vanilla_hits = self.vanilla.lookup_stem(fixed_stem)
        # Also check prefix match for files like "springobjects_통발 노랑..."
        if not vanilla_hits and "_" in stem_norm:
            vanilla_hits = self.vanilla.lookup_stem(stem_norm.split("_")[0])

        if vanilla_hits:
            hit_cats = {a.category for a in vanilla_hits}
            # Non-character exact match (Monsters, Farmer pants/shirts/hats, Buildings, springobjects, boardGame, Animals...)
            if hit_cats and not (hit_cats <= {Category.PORTRAIT, Category.SPRITE}):
                if len(hit_cats) == 1:
                    cat = next(iter(hit_cats))
                    return cat, "high", f"{prefix}（{size_str}）命中原版素材 {vanilla_hits[0].rel_path}", None
                # Prefer specific cosmetic categories over generic Maps if multiple
                for pref in (
                    Category.FARMER_BODY_BABY,
                    Category.CLOTHING_FS,
                    Category.ANIMALS_PETS_MONSTERS,
                    Category.TOOLS_WEAPONS,
                    Category.OBJECTS_FISH,
                    Category.BUILDINGS_FARM,
                    Category.CRAFTABLES_FACILITIES,
                    Category.FURNITURE_INTERIOR,
                    Category.PLANTS_TREES_CROPS,
                    Category.UI_INTERFACE,
                    Category.MAPS_TERRAIN,
                ):
                    if pref in hit_cats:
                        return pref, "high", f"{prefix}（{size_str}）命中原版素材 {vanilla_hits[0].rel_path}", None

        # 2b. Farmer Body & Baby/Toddler check BEFORE regular NPC sprites
        if BABY_WORD_RE.search(stem_norm):
            return Category.FARMER_BODY_BABY, "high", f"{prefix}（{size_str}）文件名命中宝宝/幼儿行走图关键词", None
        if FARMER_BODY_WORD_RE.search(stem_norm):
            return Category.FARMER_BODY_BABY, "high", f"{prefix}（{size_str}）文件名命中农夫体型/肤色关键词", None

        # 3. High-priority Clothing / Hair / Merge-sheet check (catches "애비게일 베일.png", "블소헤어병합용.png", "병합.png")
        if any(k in stem_norm for k in CLOTHING_KEYWORDS):
            return Category.CLOTHING_FS, "high", f"{prefix}（{size_str}）文件名命中服饰/发型关键词", None
        # Check Farmer sheet exact dimensions (pants=1920x1376, shirts=256x608, hairstyles=128x1344, hats=240x640)
        if img_size in ((1920, 1376), (256, 608), (128, 1344), (128, 672), (240, 640)):
            return Category.CLOTHING_FS, "high", f"{prefix}（{size_str}）尺寸精确匹配原版农场主服饰/发型贴图", None
        # Merge-sheet helper images (병합용 / 병합 / merge / 合并) borrow parent folder category directly
        if any(k in stem_norm for k in MERGE_SHEET_KEYWORDS):
            for kw_list, target_cat, label in (
                (CLOTHING_KEYWORDS, Category.CLOTHING_FS, "农夫服饰与发型"),
                (FURNITURE_KEYWORDS, Category.FURNITURE_INTERIOR, "家具与室内装潢"),
                (CRAFTABLES_KEYWORDS, Category.CRAFTABLES_FACILITIES, "工艺品与农场设施"),
                (PLANTS_TREES_KEYWORDS, Category.PLANTS_TREES_CROPS, "植物树木与作物"),
                (BUILDING_KEYWORDS, Category.BUILDINGS_FARM, "建筑与农场外观"),
                (MAP_TERRAIN_KEYWORDS, Category.MAPS_TERRAIN, "地图与地形"),
                (TOOLS_WEAPONS_KEYWORDS, Category.TOOLS_WEAPONS, "工具与武器"),
                (OBJECTS_FISH_KEYWORDS, Category.OBJECTS_FISH, "物品图标与鱼类"),
                (UI_KEYWORDS, Category.UI_INTERFACE, "界面UI与字体"),
                (ANIMAL_MONSTER_KEYWORDS, Category.ANIMALS_PETS_MONSTERS, "动物宠物与怪物"),
            ):
                if any(k in folder_hint_text for k in kw_list):
                    return target_cat, "high", f"{prefix}（{size_str}）合并用小图借用父目录归入{label}", None
        if any(
            k in folder_hint_text
            for k in ("发型", "头发", "服装", "服饰", "衬衫", "衬衣", "上衣", "裤子", "裙子", "帽子", "衣服", "헤어", "의상", "상의", "하의")
        ):
            return Category.CLOTHING_FS, "high", f"{prefix}（{size_str}）所在目录命中服饰/发型关键词", None

        # 4. NPC Match (filename first -> sibling/folder fallback ONLY if appropriate)
        npc = self.npcs.match_exact(fixed_stem, allow_numeric=True)
        npc_source = "文件名精确匹配"

        # If filename has Korean/Chinese NPC name attached (e.g. "세바스찬_초상화.png")
        if not npc:
            all_in_fn = self.npcs.find_all_in_text(fixed_stem, allow_numeric=True)
            if len(all_in_fn) == 1:
                npc = all_in_fn[0]
                npc_source = "文件名关键词匹配"

        if npc:
            npc = _apply_sds_context_if_needed(npc, sds_ctx_text)
            cat, conf, geo_reason = self.vanilla.classify_portrait_or_sprite(
                w, h, npc_id=npc.canonical_id, filename_hint=fixed_stem, folder_hint=folder_hint_text
            )
            if cat:
                return cat, conf, f"{prefix}，角色 {npc.folder_name}（{npc_source}）；{geo_reason}", npc

        # 5. Other cosmetic keyword checks (14 cosmetic sub-categories)
        for kw_list, target_cat, label in (
            (TOOLS_WEAPONS_KEYWORDS, Category.TOOLS_WEAPONS, "工具与武器"),
            (OBJECTS_FISH_KEYWORDS, Category.OBJECTS_FISH, "物品图标与鱼类"),
            (CRAFTABLES_KEYWORDS, Category.CRAFTABLES_FACILITIES, "工艺品与农场设施"),
            (FURNITURE_KEYWORDS, Category.FURNITURE_INTERIOR, "家具与室内装潢"),
            (PLANTS_TREES_KEYWORDS, Category.PLANTS_TREES_CROPS, "植物树木与作物"),
            (BUILDING_KEYWORDS, Category.BUILDINGS_FARM, "建筑与农场外观"),
            (MAP_TERRAIN_KEYWORDS, Category.MAPS_TERRAIN, "地图与地形"),
            (UI_KEYWORDS, Category.UI_INTERFACE, "界面UI与字体"),
            (ANIMAL_MONSTER_KEYWORDS, Category.ANIMALS_PETS_MONSTERS, "动物宠物与怪物"),
        ):
            if any(k in stem_norm for k in kw_list):
                return target_cat, "high", f"{prefix}（{size_str}）文件名命中{label}关键词", None
            if any(k in folder_hint_text for k in kw_list):
                return target_cat, "medium", f"{prefix}（{size_str}）所在目录命中{label}关键词", None

        # 6. If filename didn't match a known NPC, check if it's clearly a portrait/sprite by geometry
        # AND check if parent folder uniquely names a character (e.g., generic "1.png" inside "阿比盖尔/")
        if w and h:
            cat, conf, geo_reason = self.vanilla.classify_portrait_or_sprite(
                w, h, npc_id=None, filename_hint=fixed_stem, folder_hint=folder_hint_text
            )
            if cat in (Category.PORTRAIT, Category.SPRITE):
                # Check if folder names exactly 1 NPC
                folder_npcs = self.npcs.find_all_in_text(folder_hint_text, allow_numeric=True)
                if len(folder_npcs) == 1:
                    npc = _apply_sds_context_if_needed(folder_npcs[0], sds_ctx_text)
                    return cat, "medium", f"{prefix}，按所在目录推断角色 {npc.folder_name}；{geo_reason}", npc
                # Check if filename itself looks like a plausible custom NPC ID (clean ASCII alphabetic name, >=3 chars)
                # Never promote generic texture/numbered/UI names to custom NPC!
                if re.match(r"^[A-Za-z][A-Za-z0-9]{2,24}(?:_[A-Za-z0-9]+)?$", fixed_stem) and not re.search(
                    r"(?:texture|sheet|tile|icon|menu|button|bg|preview|sample|cover|banner|ui|hud)",
                    fixed_stem,
                    re.IGNORECASE,
                ):
                    ctx_text = f"{folder_hint_text} {unit.post_id or ''} {fixed_stem}"
                    inferred_grp = _detect_mod_group_from_text(ctx_text) or "自制NPC"
                    custom = self.npcs.make_custom_npc(fixed_stem, group=inferred_grp)
                    if custom and len(custom.canonical_id) >= 3:
                        grp_note = f"（路径命中 {inferred_grp}）" if inferred_grp != "自制NPC" else ""
                        return (
                            cat,
                            "medium",
                            f"{prefix}，按文件名归为 {inferred_grp} 角色 {custom.canonical_id}{grp_note}；{geo_reason}",
                            custom,
                        )
                # Ambiguous short/generic name (like "Mr.png" 64x416 in 209874) -> honest 99_待人工确认!
                return (
                    Category.NEEDS_REVIEW,
                    "low",
                    f"{prefix}（{size_str}）图形特征疑似{Category.SHORT_TAG[cat]}，但文件名 '{fixed_stem}' 无法高置信度确认具体角色",
                    None,
                )

        return Category.NEEDS_REVIEW, "low", f"{prefix}（{size_str}）未命中已知原版素材或明确规则", None

    def _build_loose_rel_path(
        self,
        category: str,
        npc: Optional[NpcInfo],
        fixed_filename: str,
        unit: _CollectedUnit,
    ) -> str:
        safe_file = sanitize_filename(fixed_filename)

        # Character Portrait / Sprite: keep per-source subfolder under character directory
        if category in (Category.PORTRAIT, Category.SPRITE) and npc:
            sub = unit.source_group_label or (f"[{unit.post_id}]" if unit.post_id else "散装文件")
            sub_parts = [sanitize_filename(p) for p in sub.replace("\\", "/").split("/") if p]
            sub_clean = "/".join(sub_parts) if sub_parts else "散装文件"
            return f"{category}/{npc.group}/{npc.folder_name}/{sub_clean}/{safe_file}"

        # Dialogue & Events: group by single NPC folder or 合集与通用
        if category == Category.DIALOGUE_EVENTS:
            npc_dir = npc.folder_name if npc else "合集与通用"
            if unit.source_group_label and unit.source_group_label != "散装文件":
                sub_parts = [sanitize_filename(p) for p in unit.source_group_label.replace("\\", "/").split("/") if p]
                return f"{category}/{npc_dir}/{'/'.join(sub_parts)}/{safe_file}"
            if unit.post_id:
                return f"{category}/{npc_dir}/[{unit.post_id}]/{safe_file}"
            return f"{category}/{npc_dir}/{safe_file}"

        # Farmer Body / Baby sub-bucket: 农夫体型 vs 宝宝行走图
        base_cat = category
        if category == Category.FARMER_BODY_BABY:
            ctx = f"{fixed_filename} {' '.join(unit.folder_trail)} {unit.archive_origin or ''} {unit.archive_rel_path or ''}"
            sub_bucket = "宝宝行走图" if BABY_WORD_RE.search(ctx) else "农夫体型"
            base_cat = f"{category}/{sub_bucket}"
        elif category == Category.OBJECTS_FISH:
            ctx = f"{fixed_filename} {' '.join(unit.folder_trail)} {unit.archive_origin or ''} {unit.archive_rel_path or ''}"
            if FISH_SPECIFIC_RE.search(ctx):
                base_cat = f"{category}/鱼类"

        # Non-character loose files: preserve archive/source subfolder, or group pure-number blind box into [post_id]/
        if unit.source_group_label and unit.source_group_label != "散装文件":
            sub_parts = [sanitize_filename(p) for p in unit.source_group_label.replace("\\", "/").split("/") if p]
            return f"{base_cat}/{'/'.join(sub_parts)}/{safe_file}"

        if unit.post_id:
            return f"{base_cat}/[{unit.post_id}]/{safe_file}"

        return f"{base_cat}/{safe_file}"

    # ------------------------------------------------------------------
    # Duplicate Detection
    # ------------------------------------------------------------------

    def _mark_duplicates(self, items: list[ClassifiedItem]) -> int:
        by_hash: dict[str, list[ClassifiedItem]] = {}
        for it in items:
            if it.content_hash:
                by_hash.setdefault(it.content_hash, []).append(it)

        copy_suffix_re = re.compile(r"(?:\(\d+\)|副本|copy\b)", re.IGNORECASE)
        cjk_re = re.compile(r"[\u4e00-\u9fff]")

        dup_count = 0
        for h, group in by_hash.items():
            if len(group) <= 1:
                continue

            # Priority scoring for primary copy:
            # 1. Non-blindbox path (no unknown_numbers / pure-digit folder) > blindbox path
            # 2. Complete mod_folder / loose_file > archive_mod / archive_file
            # 3. Clear Chinese / clean English name, no copy suffix, no mojibake, cleaner hierarchy
            def primary_score(it: ClassifiedItem) -> tuple:
                src_parts = [p for p in it.source_path.parts]
                has_blindbox_path = it.from_unknown_number or any(
                    p.lower().replace("-", "_") in ("unknown_numbers", "unknwon_numbers")
                    or _is_post_id_folder(p) is not None
                    for p in src_parts
                )
                not_blindbox = 0 if has_blindbox_path else 1

                kind_rank = {
                    "mod_folder": 3,
                    "loose_file": 2,
                    "archive_mod": 1,
                    "archive_file": 0,
                }.get(it.item_kind, 0)
                not_archive = 0 if it.archive_origin else 1

                # Path/name readability: prefer clear Chinese or clean English without (1)/副本/mojibake
                parent_str = it.source_path.parent.name if it.source_path.parent else ""
                name_ctx = f"{parent_str} {it.display_name}"
                has_cjk = 1 if cjk_re.search(name_ctx) else 0
                clean_no_copy_suffix = 0 if copy_suffix_re.search(str(it.source_path)) else 1
                no_mojibake = 0 if it.mojibake_restored_from else 1
                conf_rank = 2 if it.confidence == "high" else (1 if it.confidence == "medium" else 0)
                # Shallower / cleaner path preferred on tie
                shallower_path = -len(src_parts)

                return (
                    not_blindbox,
                    not_archive,
                    kind_rank,
                    has_cjk,
                    clean_no_copy_suffix,
                    no_mojibake,
                    conf_rank,
                    shallower_path,
                )

            group_sorted = sorted(group, key=primary_score, reverse=True)
            primary = group_sorted[0]
            short_gid = h[:8]
            primary.duplicate_group = short_gid
            for dup in group_sorted[1:]:
                dup.duplicate_of = primary.item_id
                dup.duplicate_group = short_gid
                dup_count += 1
        return dup_count
