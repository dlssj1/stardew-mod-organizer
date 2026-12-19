"""Utility helpers: Korean mojibake fixer, safe archive extraction, hashing, path normalization."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import unicodedata
import zipfile
from pathlib import Path
from typing import Optional

import py7zr
import rarfile

# Detect Korean Hangul characters
HANGUL_RE = re.compile(r"[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# Pure numeric / post-ID / date folder name patterns (including Windows duplicate "(2)" suffix)
PURE_NUMBER_FOLDER_RE = re.compile(r"^\s*\d+(?:\s*\(\d+\))?\s*$")

# Characters forbidden in Windows file/folder names
INVALID_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

ARCHIVE_EXTS = {".zip", ".7z", ".rar"}


def configure_unrar() -> Optional[str]:
    """Auto-detect UnRAR.exe / WinRAR.exe on Windows so rarfile works out of the box."""
    prog_dirs = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
    ]
    candidates: list[Optional[str]] = [
        shutil.which("unrar"),
        shutil.which("UnRAR"),
    ]
    for base in prog_dirs:
        if base:
            candidates.append(str(Path(base) / "WinRAR" / "UnRAR.exe"))
            candidates.append(str(Path(base) / "WinRAR" / "Rar.exe"))
    for c in candidates:
        if c and Path(c).is_file():
            rarfile.UNRAR_TOOL = str(c)
            return str(c)
    return None


def contains_hangul(text: str) -> bool:
    return bool(HANGUL_RE.search(text or ""))


def is_pure_number_folder(name: str) -> bool:
    """True for '14829', '20240512', '205782 (2)', '1', etc."""
    return bool(PURE_NUMBER_FOLDER_RE.match(name or ""))


def extract_number_from_pure_folder(name: str) -> str:
    """Extract the leading digits from '205782 (2)' -> '205782'."""
    m = re.match(r"^\s*(\d+)", name or "")
    return m.group(1) if m else (name or "").strip()


# High-frequency modern Korean Hangul syllables (~350 chars covering >95% of real Korean mod names)
COMMON_KO_SYLLABLES = set(
    "가각간갈감갑강개객거건걸검게겨격견결경계고곡곤골공과관광괴교구국군굴궁권귀규그극근글금급기긴길김"
    "까깨꺼꼬꾸끄끝나낙난날남납낭내녀년념녕노녹논놀농뇌누눈느는늘능니"
    "다단달담답당대덕도독돈돌동돼되두둔둘드득든들등디따때떠또뚜뜨"
    "라락란랄람랑래량러런럴럼레려력련렬령례로록론롤롱료루류르른를리린릴림립"
    "마막만말맘망매맥맨머먹먼멀메며면멸명모목몬몰몽묘무묵문물미민밀"
    "바박반발밤방배백번벌범법베벼벽변별병보복본볼봉부북분불붕비빈빌빛"
    "빠빨빼뻐뽀뿌쁘사삭산살삼상새색생서석선설섬성세셔소속손솔송쇄쇠쇼수숙순술숨숭숲쉬슈스승시식신실심십싱"
    "싸써쏘쓰씨아악안알암압앙애액야약양어억언얼엄업에여역연열염영예오옥온올옹와완왕왜외요욕용우욱운울움웅원월위유육윤율으은을음응의이익인일임입잉"
    "자작잔잘잠잡장재쟁저적전절점접정제조족존졸종좌죄주죽준줄중쥐즈즉즌즐증지직진질짐집징"
    "짜짝째쩌쪼쭈찌차착찬찰참창채책처척천철첨청체초촉촌총최추축춘출충취츠측층치칙친칠침칭"
    "카칼캠커컨컬컴케켜코콘콜콤콩쿠쿨퀴크큰클키킨킬타탁탄탈탐탑탕태택터턴털테텐텔토톡톤톨통퇴투툼튜트특튼틀티틴틸팀"
    "파판팔패팬퍼퍽펀펄페편평폐포폭폰폴표푸풀품풍프플피픽핀필"
    "하학한할함합항해핵행향허헌험헤혀혁현혈협형혜호혹혼홀홍화확환활황회효후훈훌훔훤휘휴흐흑흔흘흥희히힌힐힘"
)

# High-frequency GBK mojibake signature characters produced by CP949 Korean bytes
MOJIBAKE_GBK_SIGNATURES = set(
    "荤肺剧颊狼采概款咐矫府令瘤促唱啊弊捞俊栏扁窍绊惑拳檬墨鸥颇殿版荐悼拱扒备林"
    "俺贸瘤茄烹鸥颇窍绊捞弊唱促瘤令府矫咐款概采狼颊剧肺荤"
    "惯规辨备惫焙鼻扁깍깡깨꺼꼬꾸끄"
)

# Normal Chinese words that must NEVER be mangled by Korean mojibake recovery
NORMAL_CN_SAFEGUARD_WORDS = (
    "肖像", "美化", "行走", "服装", "头发", "发型", "性转", "阿比", "艾米丽",
    "哈维", "纲瑟", "艾利", "潘妮", "海莉", "谢恩", "亚历克斯", "莫里斯",
    "建筑", "家具", "地图", "动物", "宠物", "套装", "汉化", "对话", "剧情",
    "美化包", "版本", "压缩", "整合", "人物", "原版", "自制", "款", "种",
    "方尖碑", "德洛", "病娇", "前任", "德米", "寻找", "爱情", "小路", "种植",
    "前置", "模组", "大白熊", "合并", "扩展", "农场", "温室", "预览", "说明",
    "博客", "效果", "原版备份", "饰品", "服饰", "帽子", "上衣", "下装", "裤子",
    "立绘", "贴图", "素材", "合集", "补丁", "事件", "婚后", "结婚", "恋爱",
)


def normalize_fullwidth(text: str) -> str:
    """Apply Unicode NFC (combining macOS NFD Hangul) and convert fullwidth ASCII to halfwidth."""
    nfc = unicodedata.normalize("NFC", text or "")
    out = []
    for ch in nfc:
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def sanitize_filename(name: str, fallback: str = "unnamed") -> str:
    nfc = unicodedata.normalize("NFC", (name or "").strip())
    cleaned = INVALID_WIN_CHARS_RE.sub("_", nfc)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or fallback


def try_fix_korean_mojibake(text: str) -> tuple[str, bool]:
    """
    Detect and fix Korean (CP949/EUC-KR) filenames that were previously mis-decoded as GBK
    on Simplified Chinese Windows (e.g., '[CP] 付过荤肺 剧颊狼 采' -> '[CP] 마법사로 양손의 꽃').
    Uses a strict triple lock so normal Simplified Chinese names (e.g. '方尖碑', '德洛蒂', '病娇前任德米')
    are NEVER falsely mangled.
    """
    if not text or contains_hangul(text):
        return text, False
    cjk_chars = CJK_RE.findall(text)
    if len(cjk_chars) < 2:
        return text, False

    # Lock 1: Never touch strings containing normal Chinese mod terms
    if any(w in text for w in NORMAL_CN_SAFEGUARD_WORDS):
        return text, False

    try:
        raw_bytes = text.encode("gbk")
        decoded = raw_bytes.decode("cp949")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text, False

    hangul_syllables = re.findall(r"[\uac00-\ud7a3]", decoded)
    if len(hangul_syllables) < 2:
        return text, False

    # Almost every CJK char must map cleanly to a modern Hangul syllable, with zero CJK left over
    if len(CJK_RE.findall(decoded)) > 0:
        return text, False
    if len(hangul_syllables) / max(1, len(cjk_chars)) < 0.85:
        return text, False

    # Must be valid EUC-KR (KS X 1001)
    try:
        decoded.encode("euc-kr")
    except UnicodeEncodeError:
        return text, False

    # Lock 2: High-frequency modern Korean syllable density (>= 70%)
    common_hits = sum(1 for ch in hangul_syllables if ch in COMMON_KO_SYLLABLES)
    if (common_hits / len(hangul_syllables)) < 0.70:
        return text, False

    # Lock 3: At least one known GBK-from-CP949 mojibake signature character (or >= 4 common syllables with >=85% density)
    sig_hits = sum(1 for ch in cjk_chars if ch in MOJIBAKE_GBK_SIGNATURES)
    if sig_hits == 0 and not (len(hangul_syllables) >= 4 and (common_hits / len(hangul_syllables)) >= 0.85):
        return text, False

    return decoded, True


def decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """Decode a ZIP member filename safely, handling Korean CP949/EUC-KR and UTF-8."""
    name = info.filename
    # If UTF-8 flag (bit 11) is set or filename already contains valid Hangul/CJK (e.g. Unicode Extra Field)
    if (info.flag_bits & 0x800) or contains_hangul(name) or CJK_RE.search(name):
        fixed, was_fixed = try_fix_korean_mojibake(name)
        return fixed if was_fixed else name

    # Otherwise zipfile decoded raw bytes as cp437; re-encode to bytes and test encodings
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name

    # If pure ASCII, return directly
    try:
        return raw.decode("ascii")
    except UnicodeDecodeError:
        pass

    # Try UTF-8 first
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    # Try Korean CP949 / EUC-KR (primary target for Naver Cafe zips)
    for enc in ("cp949", "euc-kr", "gb18030", "shift_jis"):
        try:
            decoded = raw.decode(enc)
            return decoded
        except UnicodeDecodeError:
            continue

    return name


def _safe_extract_target(base_dir: Path, member_name: str) -> Optional[Path]:
    """Prevent ZipSlip / invalid Windows path components."""
    norm = member_name.replace("\\", "/").lstrip("/")
    parts = [sanitize_filename(p) for p in norm.split("/") if p and p not in (".", "..")]
    if not parts:
        return None
    target = base_dir.joinpath(*parts)
    try:
        target.resolve().relative_to(base_dir.resolve())
    except ValueError:
        return None
    return target


def extract_archive_recursive(
    archive_path: Path,
    dest_dir: Path,
    max_depth: int = 4,
    _depth: int = 0,
) -> tuple[bool, Optional[str]]:
    """
    Extract .zip / .7z / .rar into dest_dir with Korean filename preservation,
    and recursively extract nested archives up to max_depth.
    """
    if _depth > max_depth:
        return True, None

    ext = archive_path.suffix.lower()
    dest_dir.mkdir(parents=True, exist_ok=True)

    try:
        if ext == ".zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                for info in zf.infolist():
                    decoded_name = decode_zip_filename(info)
                    if info.is_dir() or decoded_name.endswith("/"):
                        t = _safe_extract_target(dest_dir, decoded_name)
                        if t:
                            t.mkdir(parents=True, exist_ok=True)
                        continue
                    target = _safe_extract_target(dest_dir, decoded_name)
                    if not target:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)

        elif ext == ".7z":
            with py7zr.SevenZipFile(archive_path, mode="r") as zf:
                names = zf.getnames()
                needs_safe = any(
                    any(seg != sanitize_filename(seg) for seg in n.replace("\\", "/").split("/") if seg)
                    for n in names
                )
                if not needs_safe:
                    zf.extractall(path=dest_dir)
                else:
                    # Extract member-by-member with Windows-safe sanitized path segments (strips trailing spaces/dots)
                    for member_name, bio in zf.readall().items():
                        target = _safe_extract_target(dest_dir, member_name)
                        if not target:
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with open(target, "wb") as dst:
                            shutil.copyfileobj(bio, dst)

        elif ext == ".rar":
            configure_unrar()
            with rarfile.RarFile(archive_path, "r") as rf:
                for info in rf.infolist():
                    if info.is_dir():
                        t = _safe_extract_target(dest_dir, info.filename)
                        if t:
                            t.mkdir(parents=True, exist_ok=True)
                        continue
                    target = _safe_extract_target(dest_dir, info.filename)
                    if not target:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with rf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        else:
            return False, f"unsupported_archive: {ext}"
    except Exception as exc:
        return False, f"extract_error({ext}): {exc}"

    # Check for nested archives inside dest_dir
    nested = [p for p in dest_dir.rglob("*") if p.is_file() and p.suffix.lower() in ARCHIVE_EXTS]
    for child_arch in nested:
        sub_out = child_arch.parent / f"{child_arch.stem}_unpacked"
        ok, err = extract_archive_recursive(child_arch, sub_out, max_depth=max_depth, _depth=_depth + 1)
        if ok:
            try:
                child_arch.unlink()
            except OSError:
                pass
        else:
            # Keep going even if one nested archive fails
            pass

    return True, None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_directory(dir_path: Path) -> tuple[str, int, int]:
    """Compute a deterministic content hash over all files in a directory. Returns (hash, count, total_bytes)."""
    h = hashlib.sha256()
    files = sorted(p for p in dir_path.rglob("*") if p.is_file())
    total_bytes = 0
    for f in files:
        rel = f.relative_to(dir_path).as_posix().lower()
        size = f.stat().st_size
        total_bytes += size
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(sha256_file(f).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest(), len(files), total_bytes


def read_png_dimensions(path: Path) -> Optional[tuple[int, int]]:
    """Fast PNG IHDR dimension reader without decoding pixel buffers."""
    try:
        with open(path, "rb") as f:
            hdr = f.read(24)
        if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
            w = int.from_bytes(hdr[16:20], "big")
            h = int.from_bytes(hdr[20:24], "big")
            return (w, h)
    except OSError:
        pass
    return None
