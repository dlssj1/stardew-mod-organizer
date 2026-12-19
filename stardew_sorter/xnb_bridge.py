"""Local offline XNB batch unpacker bridge (Python -> Node.js xnb-js)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BRIDGE_SCRIPT = PROJECT_ROOT / "tools" / "xnb_bridge" / "unpack_batch.mjs"


@dataclass
class XnbUnpackResult:
    path: Path
    ok: bool
    extension: Optional[str] = None
    output_file: Optional[Path] = None
    width: Optional[int] = None
    height: Optional[int] = None
    json_key_count: Optional[int] = None
    json_sample_keys: list[str] = field(default_factory=list)
    json_sample_values: list[str] = field(default_factory=list)
    error: Optional[str] = None


def _stable_id(path: Path) -> str:
    h = hashlib.sha1(str(path).encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"xnb_{h}"


def unpack_xnb_batch(
    xnb_paths: Iterable[Path],
    output_dir: Path,
    timeout_seconds: int = 180,
) -> dict[Path, XnbUnpackResult]:
    """Unpack a batch of .xnb files in a single offline Node.js invocation."""
    unique_paths: list[Path] = []
    seen: set[Path] = set()
    for p in xnb_paths:
        rp = Path(p)
        if rp not in seen and rp.is_file():
            seen.add(rp)
            unique_paths.append(rp)

    if not unique_paths:
        return {}

    if not BRIDGE_SCRIPT.is_file():
        raise FileNotFoundError(f"XNB bridge script not found: {BRIDGE_SCRIPT}")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    req_file = output_dir / "_batch_req.json"
    res_file = output_dir / "_batch_res.json"

    files_payload = [{"id": _stable_id(p), "path": str(p)} for p in unique_paths]
    req_payload = {
        "outputDir": str(output_dir),
        "resultPath": str(res_file),
        "files": files_payload,
    }
    req_file.write_text(json.dumps(req_payload, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        ["node", str(BRIDGE_SCRIPT), str(req_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        cwd=str(BRIDGE_SCRIPT.parent),
    )

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or f"node exit {proc.returncode}").strip()
        return {
            p: XnbUnpackResult(path=p, ok=False, error=f"bridge_error: {err_msg[:300]}")
            for p in unique_paths
        }

    if not res_file.is_file():
        return {
            p: XnbUnpackResult(path=p, ok=False, error="bridge_error: missing result file")
            for p in unique_paths
        }

    raw_results = json.loads(res_file.read_text(encoding="utf-8")).get("results", [])
    results_map: dict[Path, XnbUnpackResult] = {}
    for item in raw_results:
        p = Path(item["path"])
        out_f = Path(item["outputFile"]) if item.get("outputFile") else None
        results_map[p] = XnbUnpackResult(
            path=p,
            ok=bool(item.get("ok")),
            extension=item.get("extension"),
            output_file=out_f,
            width=item.get("width"),
            height=item.get("height"),
            json_key_count=item.get("jsonKeyCount"),
            json_sample_keys=item.get("jsonSampleKeys") or [],
            json_sample_values=item.get("jsonSampleValues") or [],
            error=item.get("error"),
        )
    return results_map
