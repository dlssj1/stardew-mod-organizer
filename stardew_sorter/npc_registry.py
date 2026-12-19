"""NPC alias registry: loads data/npc_aliases.json, normalizes messy names, learns custom NPCs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import json5

from .models import NpcInfo
from .utils import is_pure_number_folder, normalize_fullwidth

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALIAS_FILE = PROJECT_ROOT / "data" / "npc_aliases.json"

# Suffixes commonly attached to NPC texture/dialogue filenames
VARIANT_SUFFIX_RE = re.compile(
    r"(?:[\s_\-\.]+(?:"
    r"winter|beach|spring|summer|fall|autumn|"
    r"islandsouth_water|islandsouth|island|water|"
    r"flowerdance|festival|wedding|hospital|joja|night|rain|sleep|indoor|outdoor|"
    r"hd|2x|4x|portrait|portraits|sprite|sprites|dialogue|schedule|schedules|"
    r"ko-kr|zh-cn|en|ja-jp|"
    r"톤다운|장발|단발|기본|안경|모자|수영복|겨울|여름|봄|가을|결혼확장|성전환|ts|"
    r"c|p|s|v\d+|\d+"
    r"))+$",
    re.IGNORECASE,
)

# Inline Korean suffix directly attached without underscore (e.g., "Clint결혼확장")
ATTACHED_KO_SUFFIX_RE = re.compile(
    r"(?:결혼확장|톤다운|장발|단발|초상화|도트|스프라이트|대사|성전환|리텍|수정|버전).*$"
)

# Leading tag prefixes like "[남]", "[여]", "[CP]", "[TS]"
LEADING_TAG_RE = re.compile(r"^(?:\[[^\]]*\]|\([^\)]*\)|【[^】]*】|\s)+")

# Trailing parenthesized notes like " (가방O)", "_(적안)", "_(선글라스)", " (1)", "(젊은말론)"
TRAILING_PAREN_RE = re.compile(r"(?:[\s_\-]*\([^\)]*\)[\s_\-]*)+$")

# Words that look like English words/assets and must NEVER be treated as custom NPC IDs
NON_NPC_STEMS = {
    "portrait", "portraits", "sprite", "sprites", "character", "characters",
    "pants", "shirts", "hats", "hairstyles", "hairstyles2", "accessories",
    "farmer_base", "farmer_girl_base", "houses", "springobjects", "craftables",
    "furniture", "cursors", "boardgame", "rainy", "dialogue", "events",
    "festivals", "strings", "extra", "extradialogue", "engagementdialogue",
    "marriage", "marriagedialogue", "content", "manifest", "config",
    "png", "xnb", "assets", "images", "data", "maps", "mr", "unknown",
    "original", "원본", "기본", "병합용", "병합",
    "preview", "describe", "readme", "thumb", "thumbnail", "banner", "cover",
    "screenshot", "sample", "example", "showcase", "credit", "credits",
    "notice", "info", "guide", "manual", "bg", "ui", "menu", "button", "btn",
    "icon", "icons", "hud", "panel", "frame", "border", "window", "title",
    "logo", "font", "clock", "toolbar", "inventory", "texture", "texture_0",
    "sheet", "atlas", "tiles", "tile", "tilesheet", "object", "objects",
    "item", "items", "crop", "crops", "tree", "trees", "building", "house",
    "farm", "map", "floor", "wall", "wallpaper", "hair", "hat", "shirt",
    "dress", "shoes", "cloth", "clothing", "outfit", "cat", "dog", "horse",
    "pet", "animal", "monster", "slime", "crab", "golem",
}


class NpcRegistry:
    """Lookup & normalization engine for Vanilla, SVE, East Scarp, Ridgeside, and custom NPCs."""

    def __init__(self, alias_file: Path = DEFAULT_ALIAS_FILE) -> None:
        self.alias_file = Path(alias_file)
        self.by_id: dict[str, NpcInfo] = {}
        self.exact_map: dict[str, NpcInfo] = {}  # lowercased alias/id/ko/zh -> NpcInfo
        self.numeric_map: dict[str, NpcInfo] = {}  # pure-digit alias -> NpcInfo
        self.search_terms: list[tuple[str, NpcInfo]] = []  # sorted longest-first for substring search
        self.redirects: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.alias_file.is_file():
            return
        data = json.loads(self.alias_file.read_text(encoding="utf-8"))
        self.redirects = {k.lower(): v for k, v in (data.get("canonical_redirects") or {}).items()}

        raw_npcs = data.get("npcs") or []
        for entry in raw_npcs:
            cid = str(entry.get("id", "")).strip()
            zh = str(entry.get("zh", "")).strip()
            group = str(entry.get("group", "自制NPC")).strip()
            if not cid:
                continue
            info = NpcInfo(canonical_id=cid, zh_name=zh or cid, group=group)
            self.by_id[cid.lower()] = info

        # Resolve canonical redirect targets
        for entry in raw_npcs:
            cid = str(entry.get("id", "")).strip()
            if not cid:
                continue
            target_id = self.redirects.get(cid.lower(), cid)
            info = self.by_id.get(target_id.lower()) or self.by_id[cid.lower()]

            self._register_term(cid, info, is_exact=True)
            if entry.get("zh"):
                self._register_term(str(entry["zh"]), info, is_exact=True)
            for ko in entry.get("ko") or []:
                self._register_term(str(ko), info, is_exact=True)
            for al in entry.get("aliases") or []:
                al_s = str(al).strip()
                if not al_s:
                    continue
                if al_s.isdigit():
                    self.numeric_map[al_s] = info
                else:
                    self._register_term(al_s, info, is_exact=True)
            for num in entry.get("numeric_aliases") or []:
                num_s = str(num).strip()
                if num_s.isdigit():
                    self.numeric_map[num_s] = info

        # Register redirect keys directly
        for src_k, tgt_id in self.redirects.items():
            if tgt_id.lower() in self.by_id:
                self._register_term(src_k, self.by_id[tgt_id.lower()], is_exact=True)

        # Build longest-first search list (skip very short <=2 ASCII terms to prevent false positives)
        seen_search: set[str] = set()
        terms: list[tuple[str, NpcInfo]] = []
        for k, info in self.exact_map.items():
            if k in seen_search:
                continue
            # Ignore 1-char terms and 2-char ASCII terms for substring search
            if len(k) <= 1:
                continue
            if k.isascii() and len(k) <= 2:
                continue
            seen_search.add(k)
            terms.append((k, info))
        terms.sort(key=lambda x: len(x[0]), reverse=True)
        self.search_terms = terms

    def _register_term(self, term: str, info: NpcInfo, is_exact: bool = True) -> None:
        key = normalize_fullwidth(term).strip().lower()
        if not key:
            return
        if key.isdigit():
            self.numeric_map.setdefault(key, info)
            return
        # Prefer Vanilla > SVE > Ridgeside > East Scarp > SDS > Custom if alias collides
        if key not in self.exact_map:
            self.exact_map[key] = info
        else:
            prio = {
                "原版": 0,
                "SVE": 1,
                "里奇赛德村": 2,
                "东斯卡普": 3,
                "七宗罪(SDS)": 4,
                "自制NPC": 5,
            }
            if prio.get(info.group, 9) < prio.get(self.exact_map[key].group, 9):
                self.exact_map[key] = info

    def learn_from_mods_dir(self, mods_dir: Path) -> int:
        """
        Scan an installed Stardew Valley Mods directory to auto-learn custom NPC IDs and Chinese names
        from Content Patcher Data/NPCDispositions or Data/Characters entries.
        """
        if not mods_dir or not mods_dir.is_dir():
            return 0
        learned = 0
        for content_file in mods_dir.rglob("content.json"):
            try:
                raw = content_file.read_text(encoding="utf-8-sig", errors="replace")
                data = json5.loads(raw)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            for change in data.get("Changes") or []:
                if not isinstance(change, dict):
                    continue
                target = str(change.get("Target") or "").replace("\\", "/").lower()
                entries = change.get("Entries")
                if not isinstance(entries, dict):
                    continue
                if target in ("data/npcdispositions", "data/characters"):
                    for npc_id, val in entries.items():
                        cid = str(npc_id).strip()
                        if not cid or cid.lower() in self.by_id or cid.lower() in NON_NPC_STEMS:
                            continue
                        zh_name = ""
                        if isinstance(val, str):
                            parts = val.split("/")
                            if len(parts) >= 12 and parts[11].strip():
                                zh_name = parts[11].strip()
                        elif isinstance(val, dict):
                            dn = str(val.get("DisplayName") or "").strip()
                            if dn and "{{" not in dn:
                                zh_name = dn
                        info = NpcInfo(canonical_id=cid, zh_name=zh_name or cid, group="自制NPC")
                        self.by_id[cid.lower()] = info
                        self._register_term(cid, info)
                        if zh_name:
                            self._register_term(zh_name, info)
                        learned += 1
        return learned

    def clean_stem(self, raw_stem: str) -> str:
        """Normalize a filename stem by removing tags, fullwidth punctuation, and variant suffixes."""
        s = normalize_fullwidth(raw_stem).strip()
        # Strip leading tags like [남], [TS]
        s = LEADING_TAG_RE.sub("", s).strip()
        # Strip file extensions if present
        s = re.sub(r"\.(png|xnb|json|tbin)$", "", s, flags=re.I)
        # Strip locale like .ko-KR
        s = re.sub(r"\.[a-z]{2}-[a-z]{2}$", "", s, flags=re.I)
        # Strip MarriageDialogue prefix
        if s.lower().startswith("marriagedialogue") and len(s) > len("marriagedialogue"):
            s = s[len("MarriageDialogue") :]
        # Strip trailing parentheses like (가방O), _(적안), (1)
        s = TRAILING_PAREN_RE.sub("", s).strip(" _-.")
        # Strip attached Korean suffixes like Clint결혼확장
        s2 = ATTACHED_KO_SUFFIX_RE.sub("", s).strip(" _-.")
        if s2:
            s = s2
        # Strip standard _Winter / _Beach / _IslandSouth / _HD / _톤다운 suffixes
        s3 = VARIANT_SUFFIX_RE.sub("", s).strip(" _-.")
        if s3:
            s = s3
        return s

    def match_exact(self, raw_text: str, allow_numeric: bool = False) -> Optional[NpcInfo]:
        """Exact match against normalized filename or token."""
        if not raw_text:
            return None
        if is_pure_number_folder(raw_text) and not allow_numeric:
            return None

        cleaned = self.clean_stem(raw_text)
        key = cleaned.lower()
        if key in self.exact_map:
            return self.exact_map[key]

        # Support attached multi-form / costume digits (e.g. Arvey2, Arvey3, Lane1, Maria2, Rane1)
        no_digits = re.sub(r"\d+$", "", key).strip(" _-.")
        if no_digits and len(no_digits) >= 3 and no_digits in self.exact_map:
            return self.exact_map[no_digits]

        # Support compound costume/location suffixes separated by '_' (e.g. Sariel_Custom_Woods1 -> Sariel)
        if "_" in key:
            parts = [p for p in key.split("_") if p]
            for k in range(len(parts) - 1, 0, -1):
                cand = "_".join(parts[:k])
                if len(cand) >= 3 and cand in self.exact_map:
                    return self.exact_map[cand]
                cand_nd = re.sub(r"\d+$", "", cand).strip(" _-.")
                if len(cand_nd) >= 3 and cand_nd in self.exact_map:
                    return self.exact_map[cand_nd]

        # Also check raw normalized (before stripping) in case a name ends with something stripped
        raw_key = normalize_fullwidth(raw_text).strip().lower()
        if raw_key in self.exact_map:
            return self.exact_map[raw_key]

        # Check numeric alias ONLY if explicitly allowed AND not a pure post-ID folder
        if allow_numeric and key in self.numeric_map:
            return self.numeric_map[key]

        return None

    def match_in_text(self, text: str, allow_numeric: bool = False) -> Optional[NpcInfo]:
        """Find the best matching NPC inside a folder name or descriptive string."""
        matches = self.find_all_in_text(text, allow_numeric=allow_numeric)
        return matches[0] if matches else None

    def find_all_in_text(self, text: str, allow_numeric: bool = False) -> list[NpcInfo]:
        """Find all distinct NPCs mentioned in a descriptive folder/mod name."""
        if not text:
            return []
        if is_pure_number_folder(text):
            # Strict rule: pure-number folders NEVER match NPC aliases!
            return []

        norm = normalize_fullwidth(text).strip().lower()
        found: list[NpcInfo] = []
        seen_ids: set[str] = set()

        # First try exact cleaned stem
        exact = self.match_exact(text, allow_numeric=allow_numeric)
        if exact:
            found.append(exact)
            seen_ids.add(exact.canonical_id.lower())

        # Substring/word-boundary scan
        for term, info in self.search_terms:
            cid_low = info.canonical_id.lower()
            if cid_low in seen_ids:
                continue
            if term.isascii():
                # Word boundary match for ASCII names so 'sam' doesn't match 'sample', 'leo' doesn't match 'people'
                if re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", norm):
                    found.append(info)
                    seen_ids.add(cid_low)
            else:
                if term in norm:
                    found.append(info)
                    seen_ids.add(cid_low)

        # Numeric aliases ONLY when allow_numeric=True AND surrounded by non-digits
        # AND text contains non-digit context (so '384肖像' matches Sebastian, but '143849' or '384' folder never does!)
        if allow_numeric and re.search(r"[^\d\s\(\)_\-]", norm):
            for num_alias, info in self.numeric_map.items():
                cid_low = info.canonical_id.lower()
                if cid_low in seen_ids:
                    continue
                if re.search(rf"(?<!\d){re.escape(num_alias)}(?!\d)", norm):
                    found.append(info)
                    seen_ids.add(cid_low)

        return found

    def make_custom_npc(self, raw_id: str, zh_hint: str = "", group: str = "自制NPC") -> Optional[NpcInfo]:
        """Create a normalized custom NPC entry from an extracted CP/filename ID."""
        cleaned = self.clean_stem(raw_id)
        if not cleaned or cleaned.lower() in NON_NPC_STEMS:
            return None
        if cleaned.isdigit() or len(cleaned) <= 1:
            return None
        # Check if it actually matches a known NPC after cleaning
        known = self.match_exact(cleaned, allow_numeric=False)
        if known:
            return known
        # Capitalize cleanly if pure ASCII lowercase/mixed
        if cleaned.isascii():
            canon = cleaned[0].upper() + cleaned[1:]
        else:
            canon = cleaned
        return NpcInfo(canonical_id=canon, zh_name=zh_hint.strip() or canon, group=group or "自制NPC")
