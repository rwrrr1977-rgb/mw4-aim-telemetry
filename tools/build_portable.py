"""Build a 100% standalone, editable Portable release (`dist/AimVODAnalyzer_Portable/`).

Output structure:
  AimVODAnalyzer_Portable/
    AimVODAnalyzer.exe          # Tiny native GUI launcher (no console, PYTHONDONTWRITEBYTECODE=1)
    runtime/                    # Self-contained Python 3.12 + runtime-only site-packages (with CUDA)
    app/                        # Clean editable source code (main.py, version.json, core/, ui/)
    models/yolo11n.onnx         # Pre-exported ONNX detection model
    data/                       # games.json, hardware_presets.json, user_state.json, reports/
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSC_EXE = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")

LAUNCHER_CS = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Launcher {
    [STAThread]
    static void Main(string[] args) {
        string appDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        string pythonw = Path.Combine(appDir, "runtime", "pythonw.exe");
        string mainPy = Path.Combine(appDir, "app", "main.py");

        if (!File.Exists(pythonw) || !File.Exists(mainPy)) {
            MessageBox.Show(
                "Не найдены runtime\\pythonw.exe или app\\main.py.\nПроверьте целостность portable-папки.",
                "Aim VOD Analyzer",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }

        var psi = new ProcessStartInfo();
        psi.FileName = pythonw;
        psi.Arguments = "\"" + mainPy + "\"";
        psi.WorkingDirectory = appDir;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        psi.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        psi.EnvironmentVariables["AIMVOD_APP_DIR"] = appDir;
        psi.EnvironmentVariables["PYTHONPATH"] = Path.Combine(appDir, "app");

        try {
            Process.Start(psi);
        } catch (Exception ex) {
            MessageBox.Show(
                "Ошибка запуска Aim VOD Analyzer:\n" + ex.Message,
                "Aim VOD Analyzer",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
        }
    }
}
"""


def _compile_launcher(exe_path: Path) -> None:
    if not CSC_EXE.is_file():
        raise FileNotFoundError(f"C# compiler not found at {CSC_EXE}")
    ico_path = ROOT / "web" / "assets" / "app_icon.ico"
    with tempfile.TemporaryDirectory() as tmp:
        cs_file = Path(tmp) / "Launcher.cs"
        cs_file.write_text(LAUNCHER_CS, encoding="utf-8")
        cmd = [
            str(CSC_EXE),
            "/nologo",
            "/target:winexe",
            "/optimize+",
            "/r:System.Windows.Forms.dll",
            f"/out:{exe_path}",
        ]
        if ico_path.is_file():
            cmd.append(f"/win32icon:{ico_path}")
        cmd.append(str(cs_file))
        subprocess.run(cmd, check=True)


def _ignore_junk(_src: str, names: list[str]) -> set[str]:
    return {
        n
        for n in names
        if n in ("__pycache__", ".pytest_cache", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip")
        or n.endswith((".pyc", ".pyo"))
    }


def _copy_portable_runtime(dst_runtime: Path) -> None:
    base_py = Path(sys.base_prefix).resolve()
    venv_site = ROOT / ".venv" / "Lib" / "site-packages"
    if not venv_site.is_dir():
        raise FileNotFoundError(f"Expected .venv site-packages at {venv_site}")

    dst_runtime.mkdir(parents=True, exist_ok=True)

    # 1. Core Python 3.12 binaries & DLLs
    for fname in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        src = base_py / fname
        if src.is_file():
            shutil.copy2(src, dst_runtime / fname)

    if (base_py / "DLLs").is_dir():
        shutil.copytree(base_py / "DLLs", dst_runtime / "DLLs", ignore=_ignore_junk)

    # 2. Standard library (excluding host site-packages, tests, tkinter, idlelib)
    def _ignore_std_lib(src: str, names: list[str]) -> set[str]:
        skip = _ignore_junk(src, names)
        if Path(src).resolve() == (base_py / "Lib").resolve():
            skip.add("site-packages")
        return skip

    shutil.copytree(base_py / "Lib", dst_runtime / "Lib", ignore=_ignore_std_lib)

    # 3. Clean runtime-only site-packages from .venv
    shutil.copytree(venv_site, dst_runtime / "Lib" / "site-packages", ignore=_ignore_junk)


def build_portable(output_dir: Path | None = None) -> Path:
    out = output_dir or (ROOT / "dist" / "AimVODAnalyzer_Portable")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    print(f"[1/5] Compiling native GUI launcher -> {out / 'AimVODAnalyzer.exe'}")
    _compile_launcher(out / "AimVODAnalyzer.exe")

    print("[2/5] Copying clean editable app/ source code (Neo-Athena WebView2 UI)...")
    dst_app = out / "app"
    dst_app.mkdir(parents=True, exist_ok=True)
    for fname in ("main.py", "api.py", "version.json", "requirements_runtime.txt"):
        shutil.copy2(ROOT / fname, dst_app / fname)
    shutil.copytree(ROOT / "core", dst_app / "core", ignore=_ignore_junk)
    shutil.copytree(ROOT / "web", dst_app / "web", ignore=_ignore_junk)

    print("[3/5] Copying data/ and models/...")
    dst_data = out / "data"
    dst_data.mkdir(parents=True, exist_ok=True)
    (dst_data / "reports").mkdir(exist_ok=True)
    for fname in ("games.json", "hardware_presets.json"):
        src = ROOT / "data" / fname
        if src.is_file():
            shutil.copy2(src, dst_data / fname)

    dst_models = out / "models"
    dst_models.mkdir(parents=True, exist_ok=True)
    yolo_onnx = ROOT / "models" / "yolo11n.onnx"
    if yolo_onnx.is_file():
        shutil.copy2(yolo_onnx, dst_models / "yolo11n.onnx")

    print("[4/5] Building standalone Python 3.12 runtime/ (no __pycache__, no dev deps)...")
    _copy_portable_runtime(out / "runtime")

    print("[5/5] Done! Calculating portable folder size...")
    total_bytes = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"Portable build ready: {out} ({total_bytes / (1024 * 1024):.1f} MB)")
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    build_portable(target)
