"""Index of unpacked vanilla Stardew Valley assets for accurate offline classification."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .models import Category
from .utils import normalize_fullwidth, read_png_dimensions


@dataclass(frozen=True)
class VanillaAsset:
    rel_path: str  # e.g. "Portraits/Abigail"
    folder: str  # e.g. "Portraits" or "Characters/Monsters"
    stem: str  # e.g. "Abigail"
    ext: str  # ".png", ".json", ".tmx"
    category: str
    size: Optional[tuple[int, int]] = None


# Filename stems in TileSheets / Maps / LooseSprites that map to specific cosmetic categories
TILESHEET_CATEGORY_MAP = {
    "furniture": Category.FURNITURE_INTERIOR,
    "furniturefront": Category.FURNITURE_INTERIOR,
    "furniture_2": Category.FURNITURE_INTERIOR,
    "furniture_3": Category.FURNITURE_INTERIOR,
    "mannequins": Category.FURNITURE_INTERIOR,
    "chairtiles": Category.FURNITURE_INTERIOR,
    "craftables": Category.CRAFTABLES_FACILITIES,
    "bigcraftables": Category.CRAFTABLES_FACILITIES,
    "springobjects": Category.OBJECTS_FISH,
    "objects_2": Category.OBJECTS_FISH,
    "projectiles": Category.OBJECTS_FISH,
    "bobbers": Category.OBJECTS_FISH,
    "crops": Category.PLANTS_TREES_CROPS,
    "fruittrees": Category.PLANTS_TREES_CROPS,
    "bushes": Category.PLANTS_TREES_CROPS,
    "wildtrees": Category.PLANTS_TREES_CROPS,
    "freecactuses": Category.PLANTS_TREES_CROPS,
    "debris": Category.PLANTS_TREES_CROPS,
    "floors": Category.CRAFTABLES_FACILITIES,
    "critters": Category.ANIMALS_PETS_MONSTERS,
    "companions": Category.ANIMALS_PETS_MONSTERS,
    "weapons": Category.TOOLS_WEAPONS,
    "tools": Category.TOOLS_WEAPONS,
    "buffsicons": Category.UI_INTERFACE,
    "emotes": Category.UI_INTERFACE,
    "junimonote": Category.UI_INTERFACE,
    "secretnotesimages": Category.UI_INTERFACE,
    "animations": Category.CRAFTABLES_FACILITIES,
}

FARMER_BODY_STEMS = {
    "farmer_base",
    "farmer_girl_base",
    "farmer_base_bald",
    "farmer_girl_base_bald",
    "skincolors",
}
BABY_TODDLER_STEMS = {
    "baby",
    "baby_dark",
    "toddler",
    "toddler_dark",
    "toddler_girl",
    "toddler_girl_dark",
}

# Maps folder prefixes (CP Target or vanilla relative folder) -> Category
def classify_asset_path(target_path: str) -> tuple[Optional[str], Optional[str]]:
    """
    Classify a Stardew asset path (like CP Target 'Portraits/Abigail', 'Buildings/houses',
    'TileSheets/Craftables', 'Characters/Farmer/hats', 'Characters/Dialogue/Gunther').
    Returns (Category, extracted_npc_candidate_or_none).
    """
    norm = target_path.replace("\\", "/").strip().strip("/")
    low = norm.lower()
    parts = [p for p in norm.split("/") if p]
    low_parts = [p.lower() for p in parts]
    if low_parts and low_parts[0] == "content" and len(low_parts) > 1:
        parts = parts[1:]
        low_parts = low_parts[1:]
    if not low_parts:
        return None, None

    top = low_parts[0]
    second = low_parts[1] if len(low_parts) > 1 else ""
    last = low_parts[-1]
    last_stem = re.sub(r"\.(png|xnb|json|tbin|tmx)$", "", last)
    # Strip locale suffix like .ko-kr
    last_stem = re.sub(r"\.[a-z]{2}-[a-z]{2}$", "", last_stem)

    # 1. Dialogue / Events / Schedules / Strings / Data
    if top == "strings":
        return Category.DIALOGUE_EVENTS, None
    if top == "characters" and second in ("dialogue", "schedules"):
        npc_cand = parts[2] if len(parts) > 2 else None
        if npc_cand:
            npc_cand = re.sub(r"\.[a-z]{2}-[a-z]{2}$", "", npc_cand, flags=re.I)
            if npc_cand.lower().startswith("marriagedialogue"):
                npc_cand = npc_cand[len("MarriageDialogue") :] or None
        return Category.DIALOGUE_EVENTS, npc_cand
    if top == "data":
        if second in ("events", "festivals", "engagementdialogue", "extradialogue", "mail", "quests", "tv"):
            return Category.DIALOGUE_EVENTS, None
        if second in ("npcdispositions", "characters", "npcgiftastes", "npcgifttastes", "animationdescriptions"):
            return Category.DIALOGUE_EVENTS, None
        if second in ("crops", "fruittrees", "cookingrecipes", "craftingrecipes", "objects", "bigcraftables", "machines", "shops"):
            return Category.CROPS_RECIPES, None
        if second in ("furniture",):
            return Category.FURNITURE_CRAFTABLES, None
        if second in ("buildings", "farmanimals"):
            return Category.BUILDINGS_FARM if second == "buildings" else Category.ANIMALS_PETS_MONSTERS, None
        if second in ("hats", "shirts", "pants", "boots"):
            return Category.CLOTHING_FS, None
        return Category.DIALOGUE_EVENTS, None

    # 2. Portraits
    if top == "portraits":
        npc_cand = parts[1] if len(parts) > 1 else None
        return Category.PORTRAIT, npc_cand

    # 3. Characters (Farmer / Monsters / Baby-Toddler / Horse / NPCs)
    if top == "characters":
        if second == "farmer":
            if last_stem in FARMER_BODY_STEMS or any(s in last_stem for s in ("farmer_base", "farmer_girl_base", "skincolor")):
                return Category.FARMER_BODY_BABY, None
            return Category.CLOTHING_FS, None
        if second == "monsters":
            return Category.ANIMALS_PETS_MONSTERS, None
        if last_stem in BABY_TODDLER_STEMS or second in BABY_TODDLER_STEMS:
            return Category.FARMER_BODY_BABY, None
        if last_stem == "horse" or second == "horse":
            return Category.ANIMALS_PETS_MONSTERS, None
        npc_cand = parts[1] if len(parts) > 1 else None
        return Category.SPRITE, npc_cand

    # 4. Buildings
    if top == "buildings":
        return Category.BUILDINGS_FARM, None

    # 5. Animals
    if top == "animals":
        return Category.ANIMALS_PETS_MONSTERS, None

    # 6. TerrainFeatures (Flooring -> 06_工艺品与农场设施; Trees/Grass/Stump/HoeDirt -> 07_植物树木与作物)
    if top == "terrainfeatures":
        if last_stem.startswith("flooring") or second.startswith("flooring"):
            return Category.CRAFTABLES_FACILITIES, None
        return Category.PLANTS_TREES_CROPS, None

    # 7. LooseSprites / Fonts / Minigames
    if top in ("loosesprites", "fonts", "minigames"):
        if last_stem.startswith("fence"):
            return Category.CRAFTABLES_FACILITIES, None
        if last_stem in ("critters", "companions"):
            return Category.ANIMALS_PETS_MONSTERS, None
        return Category.UI_INTERFACE, None

    # 8. TileSheets
    if top == "tilesheets":
        base = last_stem.split("_")[0]
        if last_stem in TILESHEET_CATEGORY_MAP:
            return TILESHEET_CATEGORY_MAP[last_stem], None
        if base in TILESHEET_CATEGORY_MAP:
            return TILESHEET_CATEGORY_MAP[base], None
        if "furniture" in last_stem:
            return Category.FURNITURE_INTERIOR, None
        if "craftable" in last_stem or "floor" in last_stem:
            return Category.CRAFTABLES_FACILITIES, None
        if "crop" in last_stem or "tree" in last_stem or "bush" in last_stem:
            return Category.PLANTS_TREES_CROPS, None
        if "weapon" in last_stem or "tool" in last_stem:
            return Category.TOOLS_WEAPONS, None
        if "object" in last_stem or "projectile" in last_stem or "bobber" in last_stem:
            return Category.OBJECTS_FISH, None
        return Category.CRAFTABLES_FACILITIES, None

    # 9. Maps
    if top == "maps":
        if last_stem == "springobjects":
            return Category.OBJECTS_FISH, None
        if last_stem in ("walls_and_floors", "farmhouse_tiles"):
            return Category.FURNITURE_INTERIOR, None
        return Category.MAPS_TERRAIN, None

    # 10. VolcanoLayouts
    if top == "volcanolayouts":
        return Category.MAPS_TERRAIN, None

    return None, None


class VanillaIndex:
    """Indexes an unpacked vanilla/ directory for fast filename and image dimension lookups."""

    def __init__(self, vanilla_dir: Optional[Path] = None) -> None:
        self.vanilla_dir = Path(vanilla_dir) if vanilla_dir else None
        self.by_stem: dict[str, list[VanillaAsset]] = {}
        self.portrait_sizes: dict[str, tuple[int, int]] = {}
        self.sprite_sizes: dict[str, tuple[int, int]] = {}
        self.monster_stems: set[str] = set()
        self.animal_stems: set[str] = set()
        self.farmer_stems: set[str] = set()
        self.building_stems: set[str] = set()
        if self.vanilla_dir and self.vanilla_dir.is_dir():
            self._build()

    def _build(self) -> None:
        assert self.vanilla_dir is not None
        for f in self.vanilla_dir.rglob("*"):
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if ext not in (".png", ".json", ".tmx", ".tbin"):
                continue
            rel = f.relative_to(self.vanilla_dir).as_posix()
            rel_no_ext = rel[: -len(ext)]
            cat, _ = classify_asset_path(rel_no_ext)
            if not cat:
                continue

            size = read_png_dimensions(f) if ext == ".png" else None
            folder = f.parent.relative_to(self.vanilla_dir).as_posix()
            stem = f.stem
            stem_low = stem.lower()

            asset = VanillaAsset(
                rel_path=rel_no_ext,
                folder=folder,
                stem=stem,
                ext=ext,
                category=cat,
                size=size,
            )
            self.by_stem.setdefault(stem_low, []).append(asset)

            folder_low = folder.lower()
            if ext == ".png" and size:
                if folder_low == "portraits":
                    self.portrait_sizes[stem_low] = size
                elif folder_low == "characters":
                    self.sprite_sizes[stem_low] = size
                elif folder_low == "characters/monsters":
                    self.monster_stems.add(stem_low)
                elif folder_low == "animals":
                    self.animal_stems.add(stem_low)
                elif folder_low == "characters/farmer":
                    self.farmer_stems.add(stem_low)
                elif folder_low == "buildings":
                    self.building_stems.add(stem_low)

    def lookup_stem(self, raw_stem: str) -> list[VanillaAsset]:
        norm = normalize_fullwidth(raw_stem).strip().lower()
        if norm in self.by_stem:
            return self.by_stem[norm]
        # Try stripping common suffixes like _dangerous, _winter, _beach, _spring, etc.
        base = re.sub(
            r"[\s_]+(dangerous|winter|beach|spring|summer|fall|islandsouth|water|paintmask|hd|\d+)$",
            "",
            norm,
            flags=re.I,
        )
        if base in self.by_stem:
            return self.by_stem[base]
        return []

    def classify_portrait_or_sprite(
        self,
        width: Optional[int],
        height: Optional[int],
        npc_id: Optional[str] = None,
        filename_hint: str = "",
        folder_hint: str = "",
    ) -> tuple[Optional[str], str, str]:
        """
        Distinguish Portrait (01) vs Sprite (02) for a character texture using:
        1. Exact / integer-scaled comparison against vanilla Portraits/<npc> & Characters/<npc>
        2. Geometry rules (Sprites are 4-column narrow strips width=64 or 128 with tall aspect ratio;
           Portraits are 2-column square-cell grids: 128xN or HD >=256px wide with ratio ~1.0~3.5)
        3. Filename/folder hints as tie-breaker only (never overrides clear geometry!).
        Returns (Category, confidence, reason).
        """
        if not width or not height:
            return None, "low", "无图片尺寸信息"

        ratio = height / max(1, width)
        fn_low = normalize_fullwidth(filename_hint).lower()
        fld_low = normalize_fullwidth(folder_hint).lower()

        # 1. Exact vanilla dimension check for this NPC (handles special cases like Gunther 64x64 vs 64x128, Morris 128x128 vs 64x192!)
        if npc_id:
            nid = npc_id.lower()
            p_size = self.portrait_sizes.get(nid)
            s_size = self.sprite_sizes.get(nid)
            if p_size and s_size and p_size != s_size:
                if (width, height) == p_size:
                    return Category.PORTRAIT, "high", f"尺寸 {width}×{height} 与原版肖像完全一致"
                if (width, height) == s_size:
                    return Category.SPRITE, "high", f"尺寸 {width}×{height} 与原版行走图完全一致"
                # Check integer HD scaling of portrait (2x, 4x, 8x)
                if width >= 128 and width % p_size[0] == 0 and height % p_size[1] == 0:
                    sx, sy = width // p_size[0], height // p_size[1]
                    if sx == sy and sx in (2, 3, 4, 8):
                        return Category.PORTRAIT, "high", f"尺寸 {width}×{height} 为原版肖像 {sx}× 高清倍图"

        # 2. Strong geometry: Stardew Character Sprites
        # Standard vanilla sprite width is ALWAYS 64px (4 columns of 16px).
        # Heights are multiples of 32 (e.g. 128, 160, 192, 352, 416, 448, 640) or close (e.g. 426).
        if width == 64:
            if height == 64:
                # 64x64 is a single-tile portrait (like Gunther / Marlon / Birdie)
                return Category.PORTRAIT, "high", f"尺寸 {width}×{height}（单格 64×64 肖像）"
            if height >= 96 and (height % 32 == 0 or ratio >= 2.0):
                return Category.SPRITE, "high", f"尺寸 {width}×{height}（64px 宽 4 列竖长条，标准行走图特征）"

        # 3. Strong geometry: Standard 1x Portraits (128px wide, 2 columns of 64x64)
        if width == 128:
            # Note: hairstyles.png is 128x1344 (ratio > 10), sprites are never 128 wide unless 2x HD sprite (ratio >= 5)
            if 64 <= height <= 640 and height % 64 == 0:
                return Category.PORTRAIT, "high", f"尺寸 {width}×{height}（128px 宽 64×64 标准肖像网格）"
            if height >= 800:
                # Tall 128px sheet could be hairstyles or 2x sprite, let caller handle via keyword/vanilla
                return None, "low", f"尺寸 {width}×{height}（超长 128px 图集，非标准肖像）"

        # 3b. Single-row 2:1 HD Portraits (e.g. 128x64, 512x256, 1000x500, 2000x1000 for Gil/Wizard/Dwarf/MrQi)
        #     and 1:1 single-frame HD Portraits (e.g. 256x256, 512x512, 1000x1000) when NPC is known!
        if npc_id and width >= 128:
            if 0.45 <= ratio <= 0.56:
                return Category.PORTRAIT, "high", f"尺寸 {width}×{height}（已知角色单排 2:1 高清肖像网格）"
            if 0.90 <= ratio <= 1.10:
                return Category.PORTRAIT, "high", f"尺寸 {width}×{height}（已知角色 1:1 单格/双排高清肖像）"

        # 4. Strong geometry: HD Portraits (256px ~ 2048px wide, 2-column square cells, ratio ~ 0.8 ~ 3.5)
        # Note: samples include 512x512, 512x1024, 512x1280, 512x1536, 514x1285, 519x1038, 1000x2000, 1012x2560, 1024x2048, 1024x2560
        if width >= 256:
            # Exclude huge clothing sheets like pants.png (1920x1376 -> ratio < 0.8) or hats (960x2560)
            if 0.85 <= ratio <= 3.6:
                return Category.PORTRAIT, "high", f"尺寸 {width}×{height}（高宽比 {ratio:.2f}，符合高清肖像网格特征）"

        # 5. 2x HD Sprite (e.g. 128x896) or narrow tall sprite
        if width in (32, 48, 64, 128) and ratio >= 3.5:
            return Category.SPRITE, "medium", f"尺寸 {width}×{height}（窄长条比例 {ratio:.1f}，符合行走图特征）"

        # 6. Fallback to filename/folder hint
        if any(k in fn_low for k in ("_sprite", "sprite", "도트", "스프라이트", "行走", "_c.")):
            return Category.SPRITE, "medium", f"按文件名特征判定为行走图（尺寸 {width}×{height}）"
        if any(k in fn_low for k in ("_portrait", "portrait", "초상화", "肖像")):
            return Category.PORTRAIT, "medium", f"按文件名特征判定为肖像（尺寸 {width}×{height}）"
        if any(k in fld_low for k in ("行走", "sprite", "도트", "스프라이트")):
            return Category.SPRITE, "medium", f"按目录名特征判定为行走图（尺寸 {width}×{height}）"
        if any(k in fld_low for k in ("肖像", "立绘", "portrait", "초상화")):
            return Category.PORTRAIT, "medium", f"按目录名特征判定为肖像（尺寸 {width}×{height}）"

        return None, "low", f"尺寸 {width}×{height} 无法单独确定肖像或行走图"
