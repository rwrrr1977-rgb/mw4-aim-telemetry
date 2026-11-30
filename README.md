# MW4 Aim Telemetry

A free, offline-first sensitivity calculator, hardware True DPI calibrator, and 3-phase ADS flick analyzer for **Call of Duty: MW4 (2026) / Warzone**, **Apex Legends**, and **Fortnite**.

- **Try instantly in your browser (0 MB download, GitHub Pages):** **https://rwrrr1977-rgb.github.io/mw4-aim-telemetry/**
- **Lite Windows Desktop Build (`14.1 MB`, plain `.cmd` launcher — no unsigned `.exe`):** **[GitHub Releases (v1.2.0)](../../releases)** — adds native Win32 Raw Input **True DPI Calibrator** (up to 8000 Hz) + Windows 11 dark titlebar.
- **Full Offline VOD CUDA Build (`1.38 GB`):** optional release for local ShadowPlay/OBS CV video analysis.

Runs 100% locally (`< 1%` idle CPU/GPU), includes a **30-Second Quick Setup** mode alongside full **Pro Mode**, and switches live between **English** and **Russian**.

![Profile, Grip & True DPI](docs/screenshots/01_profile_ergonomics.png)

---

## Why I Built This (vs. Browser Converters)

Most web sensitivity calculators either push literal `1:1 cm/360°` across every scope zoom (which makes 3x–8x optics feel way too twitchy) or ignore the actual MW4 / Warzone ADS settings that change how your aim feels in-game:

- **Real `True DPI` instead of box DPI:** Most gaming mice are off by ±2–8% from their nominal DPI setting. The built-in **True DPI Calibrator** uses Win32 `WM_INPUT` (Raw Input, up to 8000 Hz) so you can measure your real physical DPI with a ruler in 10 seconds and feed it straight into all `cm/360°` and slot calculations.
- **Actual MW4 / Warzone ADS settings:**
  - `Affected` vs `Independent` ADS FOV
  - `Relative` with **Monitor Distance Coefficient (`MDC`)** (`0.00`, `1.33`, `1.78`, `2.33`, or custom) vs `Legacy`
  - `Instant` / `Gradual` / `After Zoom` transition timing
  - `Optic Position` (`Far` / `Default` / `Close`) — does **not** alter `cm/360°`, but gets factored into `ADS-hold` stability checks because `Close` amplifies visual recoil and shake
  - Ready-to-copy `0.01`-step zoom multipliers (`1x`, `Low Zoom`, `Mid Zoom`, `High Zoom`, `Sniper`)
- **Desk, grip & glide context:** Quick presets for mouse weight class (`<55g`, `55–75g`, `>75g`), pad surface (`Speed/Glass`, `Hybrid`, `Control`), usable desk width (`cm`), grip style, and `1-2-2` vs `1-3-1` finger layout (so mild ADS-in overshoots during `1-3-1` adaptation don't trigger bad Hipfire drops).
- **Optional offline VOD breakdown + Match Log:** Drop in a local ShadowPlay/OBS clip to inspect `ADS-in` (entry), `ADS-hold` (tracking), and `ADS-out` (exit) errors, visualize `Overshoot` vs `Undershoot` on a live canvas, or log match notes with 1-click `Quick Scan`.

---

## Screenshots

### MW4 / Warzone Calculator, Optic Position & Zoom Matrix
![MW4 Calculator and Zoom Matrix](docs/screenshots/02_mw4_calculator_slots.png)

### Hardware True DPI Calibrator (`WM_INPUT`)
![True DPI Calibrator](docs/screenshots/03_true_dpi_calibrator.png)

### Dynamic Flick Visualizer & 3-Phase VOD Breakdown (`ADS-in` / `ADS-hold` / `ADS-out`)
![VOD Report Breakdown](docs/screenshots/04_vod_report_breakdown.png)

### Ready MW4 / Warzone Slot Recommendations
![Ready MW4 Slot Recommendations](docs/screenshots/05_vod_slots_charts.png)

---

## Running the Portable Build (Windows 11)

1. Download `MW4_Aim_Telemetry_Portable_v1.1.0.zip` (~1.38 GB) from **[GitHub Releases](../../releases)**.
   - *Why is the archive ~1.38 GB?* It bundles a self-contained local Python 3.12 + OpenCV + ONNX Runtime CUDA runtime for offline VOD video analysis so it runs out of the box with zero installs. If you prefer a tiny download, use **Run from Source** below.
2. Unzip it anywhere (for example, `D:\Tools\MW4_Aim_Telemetry\`).
3. Run **`AimVODAnalyzer.exe`**. No Python install needed.

### Run from Source
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements_runtime.txt
python main.py
```

---

## Privacy & Anti-Cheat Note

- **100% local:** No accounts, no telemetry, no background network requests.
- **Zero game interaction:** Does not read process memory, hook DirectX, inject DLLs, draw in-game overlays, or touch Call of Duty / Ricochet files.
- **Standard Windows APIs only:** Raw Input (`WM_INPUT`) is only active while you run the ruler calibration inside the app window; VOD analysis only reads local video files you pick manually; Match Log saves plain JSON to `data/match_log.json`.

---

## VirusTotal & SHA-256 Integrity Check

- **VirusTotal Scan (`AimVODAnalyzer.exe`):** https://www.virustotal.com/gui/file/32e9f61e1b3d4fbe0638d13d7c1c3c3ed8e1cdc2176bb435d63e841230237b0e
  - *Note:* The `.zip` (`~1.38 GB`) exceeds VirusTotal's 650 MB upload cap, so the scan is for `AimVODAnalyzer.exe`. Because it is an unsigned ~34 KB C# stub that launches `runtime\pythonw.exe app\main.py` (`tools/build_portable.py`, ~45 lines), a few AV engines may flag heuristic false positives on unsigned launchers. You can inspect the launcher source in `tools/build_portable.py` or skip the `.exe` completely and run `runtime\pythonw.exe app\main.py` directly (or run from source with `python main.py`).
- **`AimVODAnalyzer.exe` (SHA-256):** `32e9f61e1b3d4fbe0638d13d7c1c3c3ed8e1cdc2176bb435d63e841230237b0e`
- **`MW4_Aim_Telemetry_Portable_v1.1.0.zip` (SHA-256):** `cc96d3970f6c244ba733001fd791aeca6383b5b82c1feceff068031735997294`

---

## Кратко на русском (RU)

Локальное desktop-приложение под Windows 11 для расчёта чувствительности и разбора ошибок наведения в **Call of Duty: MW4 (2026) / Warzone** (интерфейс на `EN` и `RU`):

- Замер реального **True DPI** сенсора по линейке через Win32 Raw Input (до 8000 Hz).
- Учёт реальных механик MW4: `Affected`/`Independent`, `Relative` (`MDC`) / `Legacy`, `Instant`/`Gradual`/`After Zoom`, положение прицела `Far`/`Default`/`Close` (без искажения `см/360°`), хват и раскладка `1-2-2` / `1-3-1`, ширина ковра.
- Матрица множителей кратности с шагом `0.01`, визуализация фликов (`Overshoot` / `Undershoot`) по фазам `ADS-in` / `ADS-hold` / `ADS-out`, офлайн-анализ VOD и локальный Журнал матчей с `Quick Scan`.
- 100% офлайн, без чтения памяти игры и вмешательства в клиент.

---

## License

MIT — see [LICENSE](LICENSE).
