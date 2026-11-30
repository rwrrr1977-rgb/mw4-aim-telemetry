"""Single source of truth for 100% portable application paths (`core/paths.py`).

All data, profiles, ONNX models, reports, backups, and temporary update files
live STRICTLY inside `APP_DIR` (never in `%APPDATA%` or Documents).

Supported layouts:
1. Portable editable layout:
     <APP_DIR>/AimVODAnalyzer.exe
     <APP_DIR>/runtime/pythonw.exe
     <APP_DIR>/app/main.py  (CODE_DIR == <APP_DIR>/app)
     <APP_DIR>/data/
     <APP_DIR>/models/
2. Frozen PyInstaller layout (`sys.frozen == True`):
     <APP_DIR>/AimVODAnalyzer.exe
     <APP_DIR>/data/
     <APP_DIR>/models/
3. Development repository layout:
     <APP_DIR>/main.py      (CODE_DIR == <APP_DIR>)
     <APP_DIR>/data/
     <APP_DIR>/models/
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _detect_dirs() -> tuple[Path, Path]:
    """Return `(app_root_dir, code_dir)`."""
    override = os.environ.get("AIMVOD_APP_DIR")
    if override:
        app_root = Path(override).resolve()
        code_dir = (app_root / "app") if (app_root / "app" / "main.py").is_file() else app_root
        return app_root, code_dir

    if getattr(sys, "frozen", False):
        app_root = Path(sys.executable).resolve().parent
        return app_root, app_root

    # This file is <code_dir>/core/paths.py
    code_dir = Path(__file__).resolve().parent.parent
    if code_dir.name == "app" and (
        (code_dir.parent / "runtime").is_dir()
        or (code_dir.parent / "AimVODAnalyzer.exe").is_file()
        or (code_dir.parent / "data").is_dir()
    ):
        return code_dir.parent, code_dir
    return code_dir, code_dir


APP_DIR, CODE_DIR = _detect_dirs()

DATA_DIR = APP_DIR / "data"
REPORTS_DIR = DATA_DIR / "reports"
MODELS_DIR = APP_DIR / "models"
RUNTIME_DIR = APP_DIR / "runtime"
BACKUP_DIR = APP_DIR / "_backup"
BACKUP_PREV_DIR = BACKUP_DIR / "app_prev"
UPDATE_TMP_DIR = APP_DIR / "_update_tmp"

GAMES_JSON = DATA_DIR / "games.json"
HW_PRESETS_JSON = DATA_DIR / "hardware_presets.json"
USER_STATE_JSON = DATA_DIR / "user_state.json"
DEFAULT_YOLO_ONNX = MODELS_DIR / "yolo11n.onnx"

VERSION_JSON = CODE_DIR / "version.json"
REQUIREMENTS_RUNTIME_TXT = CODE_DIR / "requirements_runtime.txt"
LAUNCHER_EXE = APP_DIR / "AimVODAnalyzer.exe"
