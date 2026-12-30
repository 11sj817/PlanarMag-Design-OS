"""Archive compact evidence from the V1 live PLECS temp run and hash-delete raw files."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(r"D:\Temp\19863\opencode\v1_plecs_20plus20_run")
DST = ROOT / "artifacts" / "v1_studio" / "plecs_runs" / "v1_hot_20plus20"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DST.mkdir(parents=True, exist_ok=True)
    compact = ["result.json", "assessment.json", "rpc.json", "run.log", "cleanup_manifest.json"]
    files = []
    for name in sorted(p.name for p in SRC.iterdir() if p.is_file()):
        p = SRC / name
        files.append({"name": name, "bytes": p.stat().st_size, "sha256": sha(p), "action": "copied_compact" if name in compact else "deleted_raw"})
    for name in compact:
        p = SRC / name
        if p.is_file():
            shutil.copy2(p, DST / name)
    manifest = {"source_temp_dir": str(SRC), "repo_out_dir": str(DST), "hardware": "NOT_RELEASED", "files": files,
                "total_bytes_hashed": sum(x["bytes"] for x in files), "policy": "compact JSON/log copied; raw wave.npz deleted after SHA-256/size record"}
    (DST / "raw_cleanup_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(SRC)
    print(json.dumps({"archived": [str(DST / n) for n in compact], "raw_deleted": not SRC.exists(),
                      "files": files, "total_bytes": manifest["total_bytes_hashed"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
