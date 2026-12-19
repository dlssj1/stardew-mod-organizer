"""Core data structures and category constants for Stardew Mod Sorter."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


class Category:
    FRAMEWORK = "01_前置与框架"
    UTILITY = "02_功能与辅助"

    # 03_美化外观 (14 sub-categories)
    PORTRAIT = "03_美化外观/01_人物肖像"
    SPRITE = "03_美化外观/02_人物行走图"
    FARMER_BODY_BABY = "03_美化外观/03_农夫体型与宝宝"
    CLOTHING_FS = "03_美化外观/04_农夫服饰与发型"
    FURNITURE_INTERIOR = "03_美化外观/05_家具与室内装潢"
    FURNITURE_CRAFTABLES = FURNITURE_INTERIOR  # backwards-compat alias
    CRAFTABLES_FACILITIES = "03_美化外观/06_工艺品与农场设施"
    PLANTS_TREES_CROPS = "03_美化外观/07_植物树木与作物"
    BUILDINGS_FARM = "03_美化外观/08_建筑与农场外观"
    MAPS_TERRAIN = "03_美化外观/09_地图与地形"
    TOOLS_WEAPONS = "03_美化外观/10_工具与武器"
    OBJECTS_FISH = "03_美化外观/11_物品图标与鱼类"
    ANIMALS_PETS_MONSTERS = "03_美化外观/12_动物宠物与怪物"
    UI_INTERFACE = "03_美化外观/13_界面UI与字体"
    MIXED_PACK = "03_美化外观/14_综合美化包"

    # 04_新增内容与玩法 (3 sub-categories)
    CROPS_RECIPES = "04_新增内容与玩法/01_作物食谱与物品"
    CUSTOM_NPC_MOD = "04_新增内容与玩法/02_新增NPC与大型扩展"
    DIALOGUE_EVENTS = "04_新增内容与玩法/03_对话与剧情扩展"

    VANILLA_BACKUP = "98_原版备份与说明"
    NEEDS_REVIEW = "99_待人工确认"

    TOP_GROUPS = [
        "01_前置与框架",
        "02_功能与辅助",
        "03_美化外观",
        "04_新增内容与玩法",
        "98_原版备份与说明",
        "99_待人工确认",
    ]

    ALL_ORDER = [
        FRAMEWORK,
        UTILITY,
        PORTRAIT,
        SPRITE,
        FARMER_BODY_BABY,
        CLOTHING_FS,
        FURNITURE_INTERIOR,
        CRAFTABLES_FACILITIES,
        PLANTS_TREES_CROPS,
        BUILDINGS_FARM,
        MAPS_TERRAIN,
        TOOLS_WEAPONS,
        OBJECTS_FISH,
        ANIMALS_PETS_MONSTERS,
        UI_INTERFACE,
        MIXED_PACK,
        CROPS_RECIPES,
        CUSTOM_NPC_MOD,
        DIALOGUE_EVENTS,
        VANILLA_BACKUP,
        NEEDS_REVIEW,
    ]

    CHAR_CATS = {PORTRAIT, SPRITE}
    COSMETIC_CATS = {
        PORTRAIT,
        SPRITE,
        FARMER_BODY_BABY,
        CLOTHING_FS,
        FURNITURE_INTERIOR,
        CRAFTABLES_FACILITIES,
        PLANTS_TREES_CROPS,
        BUILDINGS_FARM,
        MAPS_TERRAIN,
        TOOLS_WEAPONS,
        OBJECTS_FISH,
        ANIMALS_PETS_MONSTERS,
        UI_INTERFACE,
        MIXED_PACK,
    }

    SHORT_TAG = {
        FRAMEWORK: "前置框架",
        UTILITY: "功能辅助",
        PORTRAIT: "肖像",
        SPRITE: "行走图",
        FARMER_BODY_BABY: "体型宝宝",
        CLOTHING_FS: "服饰发型",
        FURNITURE_INTERIOR: "家具装潢",
        CRAFTABLES_FACILITIES: "工艺设施",
        PLANTS_TREES_CROPS: "植物作物",
        BUILDINGS_FARM: "建筑农场",
        MAPS_TERRAIN: "地图地形",
        TOOLS_WEAPONS: "工具武器",
        OBJECTS_FISH: "物品鱼类",
        ANIMALS_PETS_MONSTERS: "动物怪物",
        UI_INTERFACE: "界面UI",
        MIXED_PACK: "综合美化",
        CROPS_RECIPES: "作物食谱",
        CUSTOM_NPC_MOD: "新增NPC/扩展",
        DIALOGUE_EVENTS: "对话剧情",
        VANILLA_BACKUP: "原版备份",
        NEEDS_REVIEW: "待确认",
    }

    # Map legacy v1 flat categories & v2 9-subcat paths -> v3 14-subcat paths
    LEGACY_CATEGORY_MAP = {
        # v1 flat categories
        "01_人物肖像": PORTRAIT,
        "02_人物行走图": SPRITE,
        "03_肖像行走套装": MIXED_PACK,
        "04_家具与工艺品": FURNITURE_INTERIOR,
        "05_建筑与农场": BUILDINGS_FARM,
        "06_地图与地形": MAPS_TERRAIN,
        "07_界面UI": UI_INTERFACE,
        "08_动物宠物与怪物": ANIMALS_PETS_MONSTERS,
        "09_服饰与FS": CLOTHING_FS,
        "10_混合大杂烩": MIXED_PACK,
        "11_对话与剧情": DIALOGUE_EVENTS,
        "12_新增NPC模组": CUSTOM_NPC_MOD,
        "98_原版备份与说明": VANILLA_BACKUP,
        "99_待人工确认": NEEDS_REVIEW,
        # v2 9-subcat cosmetic paths
        "03_美化外观/03_农夫服饰与发型": CLOTHING_FS,
        "03_美化外观/04_家具与装饰": FURNITURE_INTERIOR,
        "03_美化外观/05_建筑与农场": BUILDINGS_FARM,
        "03_美化外观/06_地图与地形": MAPS_TERRAIN,
        "03_美化外观/07_界面UI与字体": UI_INTERFACE,
        "03_美化外观/08_动物宠物与怪物": ANIMALS_PETS_MONSTERS,
        "03_美化外观/09_综合美化包": MIXED_PACK,
    }


@dataclass
class NpcInfo:
    canonical_id: str
    zh_name: str
    group: str  # 原版 | SVE | 东斯卡普 | 里奇赛德村 | 自制NPC

    @property
    def folder_name(self) -> str:
        if self.zh_name and self.zh_name != self.canonical_id:
            return f"{self.canonical_id}_{self.zh_name}"
        return self.canonical_id


@dataclass
class ClassifiedItem:
    """Represents one unit to be copied/organized (either a whole Mod folder or a loose file)."""

    item_id: str
    item_kind: str  # "mod_folder" | "loose_file" | "archive_mod" | "archive_file"
    source_path: Path  # Original file/folder path on disk (inside user source dir)
    effective_path: Path  # Actual inspected path (may be inside temp extracted dir for archives)
    display_name: str  # Human-friendly name (restored from mojibake if needed)
    original_name: str  # Raw original folder/file name
    category: str
    confidence: str  # "high" | "medium" | "low"
    reason: str
    proposed_rel_path: str  # Relative path inside output target directory (POSIX-like or OS)

    # Optional enrichment
    npc: Optional[NpcInfo] = None
    source_post_id: Optional[str] = None  # Extracted from pure-number outer folder (e.g. "208125")
    from_unknown_number: bool = False
    mojibake_restored_from: Optional[str] = None
    archive_origin: Optional[str] = None  # e.g. "xxx.zip -> inner/path"
    mod_framework: Optional[str] = None  # "CP" | "AT" | "FS" | "SMAPI" | "XNB" | "PNG" | "JSON"
    mod_manifest_name: Optional[str] = None
    mod_author: Optional[str] = None
    ko_note_source: Optional[str] = None  # Korean text to send to translator
    zh_translation: Optional[str] = None  # Chinese translation note from sub-agent
    image_size: Optional[tuple[int, int]] = None
    thumbnail_path: Optional[Path] = None  # Generated preview thumbnail (PNG)
    preview_full_path: Optional[Path] = None  # Full preview image (PNG)
    content_hash: Optional[str] = None  # SHA-256 of file or mod content for exact duplicate detection
    duplicate_of: Optional[str] = None  # item_id of primary copy if exact duplicate
    duplicate_group: Optional[str] = None
    file_count: int = 1
    size_bytes: int = 0
    extra_tags: list[str] = field(default_factory=list)


@dataclass
class ScanReport:
    sources: list[Path]
    items: list[ClassifiedItem]
    warnings: list[str] = field(default_factory=list)
    stats_by_category: dict[str, int] = field(default_factory=dict)
    duplicate_count: int = 0
    unknown_number_count: int = 0
    mojibake_fixed_count: int = 0
    xnb_unpacked_count: int = 0
    archives_extracted_count: int = 0
