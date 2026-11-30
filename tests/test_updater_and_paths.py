"""Tests for portable paths, versioned patch updater, rollback, and Sidebar UI."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

from core import paths
from core.updater import (
    apply_zip_patch,
    compute_sha256,
    load_version_info,
    parse_semver,
    rollback_previous_version,
)
from tools.pack_patch import pack_patch


def test_version_info_and_semver() -> None:
    info = load_version_info()
    assert info.version == "1.0.0"
    assert info.schema_version >= 1
    assert parse_semver("v1.2.0") > parse_semver("1.1.9")
    assert parse_semver("1.0.0") == parse_semver("v1.0.0")


def test_pack_patch_apply_and_rollback(tmp_path: Path) -> None:
    # 1. Create a simulated portable app/ folder at v1.0.0
    sim_app = tmp_path / "app"
    (sim_app / "core").mkdir(parents=True)
    (sim_app / "ui").mkdir(parents=True)
    (sim_app / "main.py").write_text("# v1.0.0\n", encoding="utf-8")
    (sim_app / "core" / "__init__.py").write_text("", encoding="utf-8")
    (sim_app / "version.json").write_text(
        json.dumps({"version": "1.0.0", "schema_version": 1, "runtime_deps_hash": "h1"}),
        encoding="utf-8",
    )

    sim_data = tmp_path / "data"
    sim_data.mkdir()
    sim_games = sim_data / "games.json"
    sim_games.write_text(json.dumps({"games": [{"id": "cs2", "name": "CS2"}]}), encoding="utf-8")

    # 2. Build a v1.1.0 patch zip
    patch_zip = tmp_path / "app_v1.1.0.zip"
    with zipfile.ZipFile(patch_zip, "w") as zf:
        zf.writestr("app/main.py", "# v1.1.0\n")
        zf.writestr("app/core/__init__.py", "# updated\n")
        zf.writestr(
            "app/version.json",
            json.dumps({"version": "1.1.0", "schema_version": 1, "runtime_deps_hash": "h1"}),
        )
        zf.writestr(
            "data/games.json",
            json.dumps({"games": [{"id": "cs2", "name": "CS2"}, {"id": "apex", "name": "Apex Legends"}]}),
        )

    sha = compute_sha256(patch_zip)
    backup_prev = tmp_path / "_backup" / "app_prev"
    update_tmp = tmp_path / "_update_tmp"

    deps_updated, msg = apply_zip_patch(
        patch_zip,
        expected_sha256=sha,
        code_dir=sim_app,
        backup_prev_dir=backup_prev,
        tmp_dir=update_tmp,
        games_json_path=sim_games,
    )
    assert deps_updated is False
    assert "v1.1.0" in msg
    assert not update_tmp.exists()  # Zero leftover tmp files!
    assert load_version_info(sim_app / "version.json").version == "1.1.0"
    assert (backup_prev / "main.py").read_text(encoding="utf-8") == "# v1.0.0\n"

    # Verify non-destructive merge of new game in games.json
    merged_games = json.loads(sim_games.read_text(encoding="utf-8"))
    assert {g["id"] for g in merged_games["games"]} == {"cs2", "apex"}

    # 3. Rollback to v1.0.0
    rb_msg = rollback_previous_version(code_dir=sim_app, backup_prev_dir=backup_prev)
    assert "v1.0.0" in rb_msg
    assert load_version_info(sim_app / "version.json").version == "1.0.0"
    assert (sim_app / "main.py").read_text(encoding="utf-8") == "# v1.0.0\n"


def test_pack_patch_script_produces_clean_zip(tmp_path: Path) -> None:
    out_zip = pack_patch(output_dir=tmp_path)
    assert out_zip.is_file()
    with zipfile.ZipFile(out_zip, "r") as zf:
        names = zf.namelist()
    assert "app/main.py" in names
    assert "app/version.json" in names
    assert "data/games.json" in names
    assert not any("__pycache__" in n for n in names)
    assert not any("user_state.json" in n for n in names)


def test_sidebar_and_update_dialog_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.profile_store import ProfileStore
    from ui.main_window import MainWindow
    from ui.update_dialog import UpdateMaintenanceDialog

    app = QApplication.instance() or QApplication([])
    store = ProfileStore(state_path=tmp_path / "sb_state.json")
    win = MainWindow(store=store)
    assert win.stack.count() == 5
    for i in range(5):
        win.set_current_page(i)
        app.processEvents()
        assert win.stack.currentIndex() == i

    dlg = UpdateMaintenanceDialog(win)
    app.processEvents()
    dlg.close()
    win.close()
