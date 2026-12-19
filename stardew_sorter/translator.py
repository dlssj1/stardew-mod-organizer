"""Batch Korean -> Chinese translation helper with local JSON cache via tools/sub_agent.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable

from .utils import contains_hangul

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = PROJECT_ROOT / ".sorter_cache" / "ko_zh_cache.json"


class KoreanTranslator:
    """Translates Korean mod/folder names in batches via tools/sub_agent.py (DeepSeek) with disk cache."""

    def __init__(self, cache_path: Path = DEFAULT_CACHE_PATH, enabled: bool = True) -> None:
        self.cache_path = Path(cache_path)
        self.enabled = enabled
        self.cache: dict[str, str] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        if self.cache_path.is_file():
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.cache = {str(k): str(v) for k, v in data.items()}
            except Exception:
                self.cache = {}

    def _save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self.cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def translate_batch(self, texts: Iterable[str]) -> dict[str, str]:
        """Return mapping {original_korean_text: chinese_translation}."""
        unique_needed: list[str] = []
        result: dict[str, str] = {}

        for t in texts:
            s = (t or "").strip()
            if not s or not contains_hangul(s):
                continue
            if s in self.cache:
                result[s] = self.cache[s]
            elif s not in unique_needed:
                unique_needed.append(s)

        if unique_needed and self.enabled:
            try:
                if str(PROJECT_ROOT) not in sys.path:
                    sys.path.insert(0, str(PROJECT_ROOT))
                from tools.sub_agent import translate_ko_batch

                translated = translate_ko_batch(
                    unique_needed,
                    context="星露谷物语 (Stardew Valley) 韩网美化/剧情 Mod 文件夹名或文件名",
                    batch_size=60,
                )
                for orig, zh in zip(unique_needed, translated):
                    zh_clean = (zh or "").strip()
                    if zh_clean:
                        self.cache[orig] = zh_clean
                        result[orig] = zh_clean
                self._save_cache()
            except Exception as exc:
                # Non-fatal: classification still works completely offline even if API is unreachable
                print(f"[translator] Warning: batch translation skipped ({exc})", file=sys.stderr)

        return result
