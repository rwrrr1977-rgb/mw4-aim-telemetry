"""Built-in Zero-Bloat Updater, Rollback & Maintenance Manager (`core/updater.py`).

Features:
- Reads `version.json` (`version`, `schema_version`, `runtime_deps_hash`, `github_repo`).
- Optional GitHub Releases API check (stdlib `urllib.request`, zero extra deps).
- Safe local `.zip` patch installation with:
  1. Extraction to `_update_tmp/` + Zip-Slip path traversal protection + optional SHA-256 check.
  2. Exactly ONE previous backup kept in `_backup/app_prev/` (older backup deleted).
  3. Atomic-style swap of `CODE_DIR` (`app/`), preserving `data/user_state.json`, `models/`, `runtime/`.
  4. Optional non-destructive merge of newly added games in patch's `data/games.json`.
  5. Automatic `pip install --no-cache-dir -r requirements_runtime.txt` ONLY if `runtime_deps_hash` changed.
  6. Guaranteed cleanup of `_update_tmp/`.
- One-click rollback to `_backup/app_prev/`.
- Storage stats & cleanup for `data/reports/`, `_backup/`, `_update_tmp/`, and stray `__pycache__`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from core import paths


@dataclass
class VersionInfo:
    version: str = "1.0.0"
    schema_version: int = 1
    runtime_deps_hash: str = ""
    github_repo: str = ""


@dataclass
class RemoteReleaseInfo:
    latest_version: str
    is_newer: bool
    asset_name: str
    download_url: str
    release_notes: str


@dataclass
class MaintenanceStats:
    reports_count: int
    reports_mb: float
    backup_exists: bool
    backup_mb: float
    tmp_mb: float
    pycache_mb: float


def parse_semver(ver: str) -> tuple[int, ...]:
    cleaned = ver.strip().lstrip("vV")
    parts: list[int] = []
    for tok in cleaned.split("."):
        num = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) if parts else (0,)


def load_version_info(version_path: Path | None = None) -> VersionInfo:
    p = version_path or paths.VERSION_JSON
    if not p.is_file():
        return VersionInfo()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return VersionInfo(
            version=str(raw.get("version", "1.0.0")),
            schema_version=int(raw.get("schema_version", 1)),
            runtime_deps_hash=str(raw.get("runtime_deps_hash", "")),
            github_repo=str(raw.get("github_repo", "")),
        )
    except (OSError, ValueError, TypeError):
        return VersionInfo()


def save_github_repo(repo: str, version_path: Path | None = None) -> None:
    p = version_path or paths.VERSION_JSON
    info = load_version_info(p)
    payload = {
        "version": info.version,
        "schema_version": info.schema_version,
        "runtime_deps_hash": info.runtime_deps_hash,
        "github_repo": repo.strip(),
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def check_github_update(github_repo: str, current_version: str, timeout: int = 10) -> RemoteReleaseInfo:
    """Query GitHub Releases API for the latest `app_patch*.zip` / `app_v*.zip` release."""
    repo = github_repo.strip().strip("/")
    if not repo or "/" not in repo:
        raise ValueError("Укажите репозиторий в формате owner/repo (например, user/aim-vod-analyzer).")

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "AimVODAnalyzer-Updater/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = str(data.get("tag_name", "0.0.0"))
    notes = str(data.get("body", "")).strip()
    assets = data.get("assets", [])
    zip_asset = next(
        (
            a
            for a in assets
            if str(a.get("name", "")).lower().endswith(".zip")
            and ("patch" in str(a.get("name", "")).lower() or "app" in str(a.get("name", "")).lower())
        ),
        None,
    )
    if zip_asset is None:
        zip_asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".zip")), None)

    asset_name = str(zip_asset.get("name", "")) if zip_asset else ""
    dl_url = str(zip_asset.get("browser_download_url", "")) if zip_asset else ""
    is_newer = parse_semver(tag) > parse_semver(current_version)

    return RemoteReleaseInfo(
        latest_version=tag.lstrip("vV"),
        is_newer=is_newer,
        asset_name=asset_name,
        download_url=dl_url,
        release_notes=notes,
    )


def download_patch_zip(download_url: str, dest_dir: Path | None = None, timeout: int = 60) -> Path:
    target_dir = dest_dir or paths.UPDATE_TMP_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    out = target_dir / "downloaded_patch.zip"
    req = urllib.request.Request(download_url, headers={"User-Agent": "AimVODAnalyzer-Updater/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, out.open("wb") as f:
        shutil.copyfileobj(resp, f)
    return out


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_dir / member.filename).resolve()
            if not str(member_path).startswith(str(dest_resolved)):
                raise ValueError(f"Небезопасный путь в архиве: {member.filename}")
        zf.extractall(dest_dir)


def _merge_games_json(patch_games_path: Path, target_games_path: Path) -> None:
    """Add any new games from patch's `games.json` without losing custom entries."""
    if not patch_games_path.is_file():
        return
    patch_raw = json.loads(patch_games_path.read_text(encoding="utf-8"))
    if not target_games_path.is_file():
        target_games_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(patch_games_path, target_games_path)
        return
    cur_raw = json.loads(target_games_path.read_text(encoding="utf-8"))
    existing_ids = {g.get("id") for g in cur_raw.get("games", [])}
    added = False
    for g in patch_raw.get("games", []):
        if g.get("id") not in existing_ids:
            cur_raw.setdefault("games", []).append(g)
            added = True
    if added:
        target_games_path.write_text(json.dumps(cur_raw, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_zip_patch(
    zip_path: str | Path,
    expected_sha256: str | None = None,
    code_dir: Path | None = None,
    backup_prev_dir: Path | None = None,
    tmp_dir: Path | None = None,
    games_json_path: Path | None = None,
    runtime_python: Path | None = None,
) -> tuple[bool, str]:
    """Validate and apply an `app_patch.zip` with 1-slot backup and zero leftover tmp files.

    Returns `(deps_updated, message)`.
    """
    zpath = Path(zip_path)
    if not zpath.is_file():
        raise FileNotFoundError(f"Файл патча не найден: {zpath}")

    if expected_sha256:
        actual = compute_sha256(zpath)
        if actual != expected_sha256.strip().lower():
            raise ValueError(f"Несовпадение SHA-256 патча ({actual[:12]} != {expected_sha256[:12]})")

    c_dir = code_dir or paths.CODE_DIR
    b_prev = backup_prev_dir or paths.BACKUP_PREV_DIR
    t_dir = tmp_dir or paths.UPDATE_TMP_DIR
    g_json = games_json_path or paths.GAMES_JSON

    old_ver = load_version_info(c_dir / "version.json")

    if t_dir.exists():
        shutil.rmtree(t_dir, ignore_errors=True)
    t_dir.mkdir(parents=True, exist_ok=True)

    try:
        extract_root = t_dir / "extracted"
        extract_root.mkdir(parents=True, exist_ok=True)
        _safe_extract_zip(zpath, extract_root)

        # Support either flat patch (`main.py`, `core/`, `ui/`) or nested `app/` folder
        src_app = (extract_root / "app") if (extract_root / "app" / "main.py").is_file() else extract_root
        if not (src_app / "main.py").is_file() or not (src_app / "core").is_dir():
            raise ValueError("Некорректная структура патча: отсутствуют main.py или core/.")

        new_ver = load_version_info(src_app / "version.json")

        # 1. Keep strictly ONE backup in `_backup/app_prev/`
        if b_prev.exists():
            shutil.rmtree(b_prev)
        b_prev.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            c_dir,
            b_prev,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "data", "models", "runtime", "_backup", "_update_tmp"),
        )

        # 2. Replace code files inside `code_dir` (never touch user `data/user_state.json`, `models/`, `runtime/`)
        for item_name in ("main.py", "api.py", "version.json", "requirements_runtime.txt", "core", "web"):
            src_item = src_app / item_name
            dst_item = c_dir / item_name
            if not src_item.exists():
                continue
            if dst_item.is_dir():
                shutil.rmtree(dst_item)
            elif dst_item.exists():
                dst_item.unlink()
            if src_item.is_dir():
                shutil.copytree(src_item, dst_item, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(src_item, dst_item)

        # 3. Merge new games from patch's `data/games.json` if present
        patch_games = extract_root / "data" / "games.json"
        if not patch_games.is_file():
            patch_games = src_app / "data" / "games.json"
        _merge_games_json(patch_games, g_json)

        # 4. Update runtime dependencies ONLY if `runtime_deps_hash` changed
        deps_updated = False
        if (
            new_ver.runtime_deps_hash
            and old_ver.runtime_deps_hash
            and new_ver.runtime_deps_hash != old_ver.runtime_deps_hash
        ):
            py_exe = runtime_python or (paths.RUNTIME_DIR / "python.exe")
            req_file = c_dir / "requirements_runtime.txt"
            if py_exe.is_file() and req_file.is_file():
                subprocess.run(
                    [str(py_exe), "-m", "pip", "install", "--no-cache-dir", "-r", str(req_file)],
                    check=True,
                )
                deps_updated = True

        return deps_updated, f"Обновлено до v{new_ver.version} (бэкап v{old_ver.version} сохранён в _backup/app_prev)."
    finally:
        if t_dir.exists():
            shutil.rmtree(t_dir, ignore_errors=True)


def rollback_previous_version(
    code_dir: Path | None = None,
    backup_prev_dir: Path | None = None,
) -> str:
    """Restore `_backup/app_prev/` back into `code_dir`."""
    c_dir = code_dir or paths.CODE_DIR
    b_prev = backup_prev_dir or paths.BACKUP_PREV_DIR
    if not b_prev.is_dir() or not (b_prev / "main.py").is_file():
        raise FileNotFoundError("Резервная копия предыдущей версии (_backup/app_prev) не найдена.")

    prev_ver = load_version_info(b_prev / "version.json")
    for item_name in ("main.py", "api.py", "version.json", "requirements_runtime.txt", "core", "web"):
        src_item = b_prev / item_name
        dst_item = c_dir / item_name
        if not src_item.exists():
            continue
        if dst_item.is_dir():
            shutil.rmtree(dst_item)
        elif dst_item.exists():
            dst_item.unlink()
        if src_item.is_dir():
            shutil.copytree(src_item, dst_item, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(src_item, dst_item)

    return f"Выполнен откат на версию v{prev_ver.version}. Перезапустите приложение."


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def get_maintenance_stats() -> MaintenanceStats:
    reports = list(paths.REPORTS_DIR.glob("*.json")) if paths.REPORTS_DIR.is_dir() else []
    rep_bytes = _dir_size_bytes(paths.REPORTS_DIR)
    bkp_bytes = _dir_size_bytes(paths.BACKUP_DIR)
    tmp_bytes = _dir_size_bytes(paths.UPDATE_TMP_DIR)

    pyc_bytes = 0
    for p in paths.CODE_DIR.rglob("__pycache__"):
        if p.is_dir():
            pyc_bytes += _dir_size_bytes(p)

    return MaintenanceStats(
        reports_count=len(reports),
        reports_mb=round(rep_bytes / (1024 * 1024), 2),
        backup_exists=(paths.BACKUP_PREV_DIR / "main.py").is_file(),
        backup_mb=round(bkp_bytes / (1024 * 1024), 2),
        tmp_mb=round(tmp_bytes / (1024 * 1024), 2),
        pycache_mb=round(pyc_bytes / (1024 * 1024), 2),
    )


def cleanup_maintenance(
    clear_reports: bool = False,
    clear_backup: bool = False,
    clear_tmp: bool = True,
    clear_pycache: bool = True,
) -> float:
    """Clean selected temporary/cache directories and return freed MB."""
    freed = 0
    if clear_tmp and paths.UPDATE_TMP_DIR.exists():
        freed += _dir_size_bytes(paths.UPDATE_TMP_DIR)
        shutil.rmtree(paths.UPDATE_TMP_DIR, ignore_errors=True)
    if clear_pycache:
        for p in list(paths.CODE_DIR.rglob("__pycache__")):
            if p.is_dir():
                freed += _dir_size_bytes(p)
                shutil.rmtree(p, ignore_errors=True)
    if clear_reports and paths.REPORTS_DIR.is_dir():
        for f in list(paths.REPORTS_DIR.glob("*")):
            if f.is_file():
                freed += f.stat().st_size
                f.unlink(missing_ok=True)
    if clear_backup and paths.BACKUP_DIR.exists():
        freed += _dir_size_bytes(paths.BACKUP_DIR)
        shutil.rmtree(paths.BACKUP_DIR, ignore_errors=True)
    return round(freed / (1024 * 1024), 2)


def restart_application() -> None:
    """Relaunch via `AimVODAnalyzer.exe` (portable) or current Python interpreter."""
    if paths.LAUNCHER_EXE.is_file():
        subprocess.Popen([str(paths.LAUNCHER_EXE)], cwd=str(paths.APP_DIR))
    else:
        subprocess.Popen([sys.executable, str(paths.CODE_DIR / "main.py")], cwd=str(paths.APP_DIR))
