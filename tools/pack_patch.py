"""One-click patch packager (`tools/pack_patch.py`).

Creates a clean `dist/app_vX.Y.Z.zip` containing ONLY app code + `games.json`
(NO `__pycache__`, NO tests, NO `data/user_state.json`, NO `models/`, NO `runtime/`),
plus a matching `.sha256` file for GitHub Releases or local transfer.
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pack_patch(output_dir: Path | None = None) -> Path:
    ver_data = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    version = ver_data.get("version", "1.0.0")
    out_dir = output_dir or (ROOT / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"app_v{version}.zip"

    include_files = ["main.py", "api.py", "version.json", "requirements_runtime.txt"]
    include_dirs = ["core", "web"]

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for fname in include_files:
            fpath = ROOT / fname
            if fpath.is_file():
                zf.write(fpath, arcname=f"app/{fname}")

        for dname in include_dirs:
            dpath = ROOT / dname
            for f in dpath.rglob("*"):
                if not f.is_file():
                    continue
                if "__pycache__" in f.parts or f.suffix in (".pyc", ".pyo"):
                    continue
                rel = f.relative_to(ROOT)
                zf.write(f, arcname=f"app/{rel.as_posix()}")

        games_json = ROOT / "data" / "games.json"
        if games_json.is_file():
            zf.write(games_json, arcname="data/games.json")

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (out_dir / f"app_v{version}.zip.sha256").write_text(f"{sha}  {zip_path.name}\n", encoding="utf-8")
    print(f"Packed: {zip_path} ({zip_path.stat().st_size / 1024:.1f} KB)")
    print(f"SHA-256: {sha}")
    return zip_path


if __name__ == "__main__":
    pack_patch()
