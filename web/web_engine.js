/* ==========================================================================
   Pure-JS Client-Side Engine Fallback (`web/web_engine.js`)
   Activates ONLY when running in a standard web browser (e.g. GitHub Pages)
   where `window.pywebview` is not present. Mirrors `core/math_engine.py`,
   `core/hardware_profile.py`, `core/profile_store.py`, and `core/match_log.py`
   using localStorage so the full Leica Graphite UI runs with 0 MB download.
   ========================================================================== */

(() => {
  if (window.pywebview && window.pywebview.api) return;

  const CM_PER_INCH = 2.54;
  const ASPECT_16_9 = 16.0 / 9.0;
  const ASPECT_4_3 = 4.0 / 3.0;
  const MW4_INDEPENDENT_BASE_HFOV = 80.0;
  const STORAGE_KEY = "mw4_aim_telemetry_web_v12";
  const MLOG_KEY = "mw4_aim_telemetry_mlog_v12";

  const GRIP_CORRIDOR = {
    palm: [32, 58],
    claw: [26, 46],
    fingertip: [20, 38],
    hybrid: [24, 48],
  };

  const GAMES = {
    call_of_duty: {
      id: "call_of_duty",
      name: "Call of Duty: MW4 (2026) / Warzone",
      engine: "IW 2026",
      yaw: 0.0066,
      fov_type: "HFOV_16_9",
      fov_min: 60,
      fov_max: 120,
      default_fov: 120,
      fov_locked: false,
      default_sens: 2.9,
      sens_unit: "scalar",
      sens_decimals: 2,
      ads_decimals: 2,
      default_mdv_coeff: 1.33,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "1x (Iron / Red Dot)", zoom_factor: 1.15, multiplier: 0.90 },
        { label: "Low Zoom (2x–3x)", zoom_factor: 2.25, multiplier: 0.92 },
        { label: "Mid Zoom (4x–5x)", zoom_factor: 4.5, multiplier: 0.95 },
        { label: "High Zoom (6x–8x)", zoom_factor: 7.0, multiplier: 0.98 },
        { label: "Sniper (10x+)", zoom_factor: 10.5, multiplier: 1.00 },
      ],
    },
    apex_legends: {
      id: "apex_legends",
      name: "Apex Legends",
      engine: "Source (Respawn)",
      yaw: 0.022,
      fov_type: "HFOV_4_3",
      fov_min: 70,
      fov_max: 110,
      default_fov: 110,
      fov_locked: false,
      default_sens: 1.2,
      sens_unit: "scalar",
      sens_decimals: 2,
      ads_decimals: 2,
      default_mdv_coeff: 1.33,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "1x (HCOG / Holo)", zoom_factor: 1.25, multiplier: 1.0 },
        { label: "2x (Bruiser)", zoom_factor: 2.0, multiplier: 1.0 },
        { label: "3x (Ranger)", zoom_factor: 3.0, multiplier: 1.0 },
        { label: "4x–8x (Sniper)", zoom_factor: 6.0, multiplier: 1.0 },
      ],
    },
    fortnite: {
      id: "fortnite",
      name: "Fortnite",
      engine: "Unreal Engine 5",
      yaw: 0.005555,
      fov_type: "HFOV_16_9",
      fov_min: 80,
      fov_max: 80,
      default_fov: 80,
      fov_locked: true,
      default_sens: 6.4,
      sens_unit: "percent",
      sens_decimals: 1,
      ads_decimals: 1,
      default_mdv_coeff: 0.0,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "Targeting (ADS)", zoom_factor: 1.35, multiplier: 0.55 },
        { label: "Scope", zoom_factor: 4.0, multiplier: 0.50 },
      ],
    },
    battlefield: {
      id: "battlefield",
      name: "Battlefield (2042 / Frostbite)",
      engine: "Frostbite",
      yaw: 0.0022222222,
      fov_type: "VFOV",
      fov_min: 50,
      fov_max: 105,
      default_fov: 74,
      fov_locked: false,
      default_sens: 10.0,
      sens_unit: "scalar",
      sens_decimals: 1,
      ads_decimals: 0,
      default_mdv_coeff: 1.33,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "1x (Iron/RDS)", zoom_factor: 1.25, multiplier: 1.0 },
        { label: "2x", zoom_factor: 2.0, multiplier: 1.0 },
        { label: "4x", zoom_factor: 4.0, multiplier: 1.0 },
      ],
    },
    cs2: {
      id: "cs2",
      name: "Counter-Strike 2",
      engine: "Source 2",
      yaw: 0.022,
      fov_type: "HFOV_4_3",
      fov_min: 90,
      fov_max: 90,
      default_fov: 90,
      fov_locked: true,
      default_sens: 0.85,
      sens_unit: "scalar",
      sens_decimals: 2,
      ads_decimals: 2,
      default_mdv_coeff: 1.3333,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "Zoom 1 (AWP 2.25x)", zoom_factor: 2.25, multiplier: 1.0 },
        { label: "Zoom 2 (AWP 9x)", zoom_factor: 9.0, multiplier: 1.0 },
      ],
    },
    valorant: {
      id: "valorant",
      name: "VALORANT",
      engine: "Unreal Engine 4",
      yaw: 0.07,
      fov_type: "HFOV_16_9",
      fov_min: 103,
      fov_max: 103,
      default_fov: 103,
      fov_locked: true,
      default_sens: 0.25,
      sens_unit: "scalar",
      sens_decimals: 3,
      ads_decimals: 2,
      default_mdv_coeff: 0.0,
      default_zoom_tiers: [
        { label: "Hipfire", zoom_factor: 1.0, multiplier: 1.0 },
        { label: "1.25x (Vandal/Phantom)", zoom_factor: 1.25, multiplier: 1.0 },
        { label: "2.5x (Operator)", zoom_factor: 2.5, multiplier: 1.0 },
      ],
    },
  };

  const rad = (d) => (d * Math.PI) / 180;
  const deg = (r) => (r * 180) / Math.PI;

  function hfovToVfov(hfov, aspect) {
    return deg(2 * Math.atan(Math.tan(rad(hfov) / 2) / aspect));
  }
  function vfovToHfov(vfov, aspect) {
    return deg(2 * Math.atan(Math.tan(rad(vfov) / 2) * aspect));
  }
  function gameFovToVfov(fov, fovType) {
    if (fovType === "VFOV") return fov;
    if (fovType === "HFOV_4_3") return hfovToVfov(fov, ASPECT_4_3);
    return hfovToVfov(fov, ASPECT_16_9);
  }
  function calcCm360(dpi, sens, yaw, mult = 1.0) {
    const denom = Math.max(1e-9, dpi * sens * yaw * mult);
    return (360.0 / denom) * CM_PER_INCH;
  }
  function calcMdcMult(hipVfov, adsVfov, mdc) {
    const tHip = Math.tan(rad(hipVfov) / 2);
    const tAds = Math.tan(rad(adsVfov) / 2);
    if (mdc <= 1e-6) return tAds / tHip;
    return Math.atan(mdc * tAds) / Math.atan(mdc * tHip);
  }

  function defaultProfile(g) {
    return {
      game_id: g.id,
      dpi: 1600,
      sensitivity: g.default_sens,
      fov: g.default_fov,
      polling_hz: 1000,
      mdv_coeff: g.default_mdv_coeff,
      ads_fov_mode: "affected",
      ads_sens_type: "relative",
      ads_transition_timing: "gradual",
      optic_position: "far",
      zoom_tiers: g.default_zoom_tiers.map((t) => ({ ...t })),
    };
  }

  function loadStore() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
      if (raw && raw.game_profiles) return raw;
    } catch (_) {}
    const profiles = {};
    Object.values(GAMES).forEach((g) => { profiles[g.id] = defaultProfile(g); });
    return {
      active_game_id: "call_of_duty",
      use_true_dpi: true,
      language: "en",
      preset_history: [],
      hardware_profile: {
        mouse: { dpi_x: 1600, dpi_y: 1600, true_dpi_x: null, true_dpi_y: null, polling_hz: 1000, external_accel: "Off", motion_sync: false, angle_snapping: false, ripple_control: false },
        surface: { width_cm: 49, height_cm: 42 },
        mouse_weight_class: "ultralight",
        pad_surface_type: "speed_glass",
        grip_type: "claw",
        finger_layout: "1-2-2",
        space_cm: 49,
      },
      game_profiles: profiles,
    };
  }

  function loadMlog() {
    try {
      const raw = JSON.parse(localStorage.getItem(MLOG_KEY) || "[]");
      if (Array.isArray(raw)) return raw;
    } catch (_) {}
    return [];
  }

  const store = loadStore();
  let matchLog = loadMlog();
  const saveStore = () => { try { localStorage.setItem(STORAGE_KEY, JSON.stringify(store)); } catch (_) {} };
  const saveMlog = () => { try { localStorage.setItem(MLOG_KEY, JSON.stringify(matchLog)); } catch (_) {} };

  function effDpiFor(prof) {
    const hw = store.hardware_profile;
    if (store.use_true_dpi) return hw.mouse.true_dpi_x || hw.mouse.dpi_x || 1600;
    return prof.dpi || 1600;
  }

  function buildHardwareState() {
    const hw = store.hardware_profile;
    const isEn = store.language === "en";
    const ctrlMap = { speed_glass: 0.18, hybrid: 0.52, control: 0.84 };
    const wMod = { ultralight: -0.04, medium: 0.0, heavy: 0.08 };
    const ctrl = Math.max(0.05, Math.min(1.0, (ctrlMap[hw.pad_surface_type] ?? 0.5) + (wMod[hw.mouse_weight_class] ?? 0)));
    const eff = hw.mouse.true_dpi_x || hw.mouse.dpi_x || 1600;
    const dev = hw.mouse.true_dpi_x ? ((hw.mouse.true_dpi_x - hw.mouse.dpi_x) / hw.mouse.dpi_x) * 100 : null;
    const warns = [];
    if (hw.mouse.angle_snapping) warns.push(isEn ? "Angle Snapping enabled — turn off for pure raw trajectory." : "Включён Angle Snapping — отключи для чистой траектории.");
    if (hw.mouse.ripple_control) warns.push(isEn ? "Ripple Control adds micro-smoothing latency." : "Ripple Control добавляет микросглаживание.");
    return {
      profile: hw,
      derived: {
        effective_dpi_x: eff,
        dpi_deviation_x: dev,
        surface_control_index: ctrl,
        jitter_tolerance_multiplier: 1.0 + (1.0 - ctrl) * 0.45,
        step_min_pct: ctrl < 0.35 ? 3 : 4,
        step_max_pct: ctrl < 0.35 ? 5.5 : 8.5,
        warnings: warns,
      },
    };
  }

  function buildGameState() {
    const gid = store.active_game_id;
    const preset = GAMES[gid] || GAMES.call_of_duty;
    if (!store.game_profiles[gid]) store.game_profiles[gid] = defaultProfile(preset);
    const prof = store.game_profiles[gid];
    const hw = store.hardware_profile;
    const effDpi = effDpiFor(prof);
    const cm360 = calcCm360(effDpi, prof.sensitivity, preset.yaw, 1.0);
    const cm180 = cm360 / 2;
    const vfov = gameFovToVfov(prof.fov, preset.fov_type);
    const hfov = vfovToHfov(vfov, ASPECT_16_9);

    const [cMin, cMax] = GRIP_CORRIDOR[hw.grip_type] || [24, 48];
    const fits180 = cm180 <= hw.space_cm * 0.88;
    const inCorr = cm360 >= cMin && cm360 <= cMax;
    const isEn = store.language === "en";
    let ergoMsg = isEn
      ? `Great balance: ${cm360.toFixed(1)} cm/360° (180° = ${cm180.toFixed(1)} cm) fits ${hw.grip_type} grip corridor (${cMin}–${cMax} cm) and clears desk width (${hw.space_cm} cm).`
      : `Отличный баланс: ${cm360.toFixed(1)} см/360° (180° = ${cm180.toFixed(1)} см) в коридоре хвата (${cMin}–${cMax} см) и помещается на ковре (${hw.space_cm} см).`;
    let ergoStatus = "optimal";
    if (!fits180) {
      ergoStatus = "warn";
      ergoMsg = isEn
        ? `Desk space tight: 180° turn needs ${cm180.toFixed(1)} cm vs ${hw.space_cm} cm pad width — raise sens slightly or widen mouse space.`
        : `Мало места на столе: разворот 180° требует ${cm180.toFixed(1)} см при ширине зоны ${hw.space_cm} см — слегка повысь сенсу или расширь зону.`;
    } else if (!inCorr) {
      ergoStatus = "warn";
      ergoMsg = isEn
        ? `${cm360.toFixed(1)} cm/360° is outside typical ${hw.grip_type} corridor (${cMin}–${cMax} cm).`
        : `${cm360.toFixed(1)} см/360° выходит за типичный коридор хвата (${cMin}–${cMax} см).`;
    }

    const baseAdsVfov = prof.ads_fov_mode === "independent" ? hfovToVfov(MW4_INDEPENDENT_BASE_HFOV, ASPECT_16_9) : vfov;
    const zoomTable = prof.zoom_tiers.map((t) => {
      const zf = Math.max(1.0, Number(t.zoom_factor) || 1.0);
      const mult = zf <= 1.0 ? 1.0 : Number(t.multiplier) || 1.0;
      const effVfov = zf <= 1.0 ? vfov : deg(2 * Math.atan(Math.tan(rad(baseAdsVfov) / 2) / zf));
      const effHfov = vfovToHfov(effVfov, ASPECT_16_9);
      const isLegacy = prof.ads_sens_type === "legacy";
      const rec = zf <= 1.0 ? 1.0 : (isLegacy ? effVfov / vfov : calcMdcMult(vfov, effVfov, prof.mdv_coeff));
      const slotCm = zf <= 1.0 ? cm360 : calcCm360(effDpi, prof.sensitivity, preset.yaw, mult * (effVfov / vfov));
      return {
        label: t.label,
        zoom_factor: zf,
        multiplier: mult,
        effective_vfov_deg: effVfov,
        effective_hfov_deg: effHfov,
        cm_per_360: slotCm,
        mdc_recommended_multiplier: Math.round(rec * 100) / 100,
        legacy_mode: isLegacy,
      };
    });

    return {
      active_game_id: gid,
      use_true_dpi: store.use_true_dpi,
      effective_dpi: effDpi,
      is_true_dpi: !!hw.mouse.true_dpi_x,
      preset,
      profile: prof,
      metrics: {
        cm_per_360: cm360,
        cm_per_180: cm180,
        edpi: effDpi * prof.sensitivity,
        vfov,
        hfov_16_9: hfov,
        ergonomics: { status: ergoStatus, corridor_min_cm: cMin, corridor_max_cm: cMax, message: ergoMsg },
      },
      zoom_table: zoomTable,
      preset_history: store.preset_history || [],
    };
  }

  window.__IS_WEB_MODE = true;
  window.pywebview = {
    api: {
      set_window_title: () => {},
      detect_compute_backend: async () => ({ backend: "WEB" }),
      get_initial_state: async () => ({
        version: { version: "1.2.0-web" },
        language: store.language,
        backend: "WEB",
        app_dir: "browser",
        games: Object.values(GAMES).map((g) => ({ id: g.id, name: g.name, sens_unit: g.sens_unit, default_fov: g.default_fov })),
        game_state: buildGameState(),
        hardware_state: buildHardwareState(),
        match_log: matchLog,
      }),
      set_language: async (lang) => {
        if (lang === "en" || lang === "ru") { store.language = lang; saveStore(); }
        return { ok: true, language: store.language, game_state: buildGameState(), hardware_state: buildHardwareState(), advisor: null };
      },
      select_game: async (gid) => {
        if (GAMES[gid]) { store.active_game_id = gid; saveStore(); }
        return buildGameState();
      },
      update_game_profile: async (p) => {
        const prof = store.game_profiles[store.active_game_id];
        if ("use_true_dpi" in p) store.use_true_dpi = !!p.use_true_dpi;
        if (!store.use_true_dpi && "dpi" in p) prof.dpi = Math.max(50, Number(p.dpi) || 1600);
        if ("sensitivity" in p) prof.sensitivity = Math.max(0.01, Number(p.sensitivity) || prof.sensitivity);
        if ("fov" in p) prof.fov = Number(p.fov) || prof.fov;
        if ("mdv_coeff" in p) prof.mdv_coeff = Math.max(0, Number(p.mdv_coeff) || 0);
        if (p.ads_fov_mode) prof.ads_fov_mode = p.ads_fov_mode;
        if (p.ads_sens_type) prof.ads_sens_type = p.ads_sens_type;
        if (p.ads_transition_timing) prof.ads_transition_timing = p.ads_transition_timing;
        if (p.optic_position) prof.optic_position = p.optic_position;
        saveStore();
        return buildGameState();
      },
      apply_mdc_multipliers: async () => {
        const gs = buildGameState();
        store.game_profiles[store.active_game_id].zoom_tiers = gs.zoom_table.map((z) => ({
          label: z.label, zoom_factor: z.zoom_factor, multiplier: z.zoom_factor <= 1 ? 1.0 : z.mdc_recommended_multiplier,
        }));
        saveStore();
        return buildGameState();
      },
      update_zoom_tiers: async (tiers) => {
        if (Array.isArray(tiers) && tiers.length) {
          store.game_profiles[store.active_game_id].zoom_tiers = tiers;
          saveStore();
        }
        return buildGameState();
      },
      reset_zoom_tiers: async () => {
        const g = GAMES[store.active_game_id];
        store.game_profiles[store.active_game_id].zoom_tiers = g.default_zoom_tiers.map((t) => ({ ...t }));
        saveStore();
        return buildGameState();
      },
      save_preset_snapshot: async (name) => {
        const prof = store.game_profiles[store.active_game_id];
        const snap = {
          id: Math.random().toString(36).slice(2, 10),
          name: (name || "").trim() || `Preset ${new Date().toLocaleTimeString().slice(0, 5)}`,
          created_at: new Date().toISOString().slice(0, 16).replace("T", " "),
          game_id: store.active_game_id,
          profile: JSON.parse(JSON.stringify(prof)),
        };
        store.preset_history.unshift(snap);
        store.preset_history = store.preset_history.slice(0, 20);
        saveStore();
        return { ok: true, snapshot: snap, game_state: buildGameState() };
      },
      restore_preset_snapshot: async (id) => {
        const snap = (store.preset_history || []).find((s) => s.id === id);
        if (!snap) return { ok: false };
        store.active_game_id = snap.game_id;
        store.game_profiles[snap.game_id] = JSON.parse(JSON.stringify(snap.profile));
        saveStore();
        return { ok: true, game_state: buildGameState(), hardware_state: buildHardwareState() };
      },
      delete_preset_snapshot: async (id) => {
        store.preset_history = (store.preset_history || []).filter((s) => s.id !== id);
        saveStore();
        return { ok: true, game_state: buildGameState() };
      },
      update_hardware_profile: async (p) => {
        const hw = store.hardware_profile;
        if (p.mouse) Object.assign(hw.mouse, p.mouse);
        if (p.mouse_weight_class) hw.mouse_weight_class = p.mouse_weight_class;
        if (p.pad_surface_type) hw.pad_surface_type = p.pad_surface_type;
        if (p.grip_type) hw.grip_type = p.grip_type;
        if (p.finger_layout) hw.finger_layout = p.finger_layout;
        if (p.space_cm) hw.space_cm = Number(p.space_cm) || 49;
        saveStore();
        return { hardware_state: buildHardwareState(), game_state: buildGameState() };
      },
      convert_sensitivity_live: async (p) => {
        const src = GAMES[p.src_game_id] || GAMES.call_of_duty;
        const dst = GAMES[p.dst_game_id] || GAMES.cs2;
        const srcCm = calcCm360(p.src_dpi, p.src_sens, src.yaw);
        const dstSens = (360.0 * CM_PER_INCH) / (srcCm * p.dst_dpi * dst.yaw);
        const sVfov = gameFovToVfov(p.src_fov, src.fov_type);
        const dVfov = gameFovToVfov(p.dst_fov, dst.fov_type);
        return {
          converted_sens: Number(dstSens.toFixed(dst.sens_decimals)),
          dst_sens_unit: dst.sens_unit,
          src_cm360: srcCm,
          dst_cm360: calcCm360(p.dst_dpi, dstSens, dst.yaw),
          src_vfov: Number(sVfov.toFixed(1)),
          dst_vfov: Number(dVfov.toFixed(1)),
        };
      },
      get_match_log: async () => ({ ok: true, entries: matchLog }),
      add_match_log_entry: async (p) => {
        const gs = buildGameState();
        const prof = gs.profile;
        const entry = {
          id: Math.random().toString(36).slice(2, 10),
          title: (p.title || "").trim() || `Match ${new Date().toLocaleTimeString().slice(0, 5)}`,
          played_at: new Date().toISOString().slice(0, 16).replace("T", " "),
          mode_weapon: (p.mode_weapon || "").trim(),
          preset_summary: `Sens ${prof.sensitivity} · ${gs.effective_dpi.toFixed(0)} DPI · FOV ${prof.fov} · MDC ${Number(prof.mdv_coeff).toFixed(2)}`,
          tags: Array.isArray(p.tags) ? p.tags : [],
          notes: (p.notes || "").trim(),
          has_video: false,
          video_name: "",
        };
        matchLog.unshift(entry);
        matchLog = matchLog.slice(0, 50);
        saveMlog();
        return { ok: true, entry, entries: matchLog };
      },
      delete_match_log_entry: async (id) => {
        matchLog = matchLog.filter((m) => m.id !== id);
        saveMlog();
        return { ok: true, entries: matchLog };
      },
      pick_match_video_path: async () => ({ ok: false, message: store.language === "en" ? "Local video Quick Scan requires the Windows Desktop app." : "Локальный Quick Scan видео доступен в Desktop-версии Windows." }),
      attach_match_video: async () => ({ ok: false, message: store.language === "en" ? "Desktop app required for local video files." : "Для видеофайлов нужна Desktop-версия." }),
      quick_scan_match: async () => ({ ok: false, message: store.language === "en" ? "Desktop app required for CV video analysis." : "Для CV-анализа видео нужна Desktop-версия." }),
      import_text_config: async () => ({ ok: false, message: store.language === "en" ? "Config file import is available in the Desktop app." : "Импорт конфига доступен в Desktop-версии." }),
      start_dpi_calibration: async () => ({ counts: 0, polling_hz_est: 0, true_dpi: null, deviation_pct: null }),
      poll_dpi_calibration: async () => ({ counts: 0, polling_hz_est: 0, true_dpi: null, deviation_pct: null }),
      stop_dpi_calibration: async () => ({ counts: 0, polling_hz_est: 0, true_dpi: null, deviation_pct: null }),
      reset_dpi_calibration: async () => ({ counts: 0, polling_hz_est: 0, true_dpi: null, deviation_pct: null }),
      choose_vod_file: async () => ({ ok: false, message: store.language === "en" ? "Offline VOD CV analysis runs in the Windows Desktop build (see GitHub Releases)." : "Офлайн VOD-анализ работает в Desktop-версии Windows (GitHub Releases)." }),
      start_vod_analysis: async () => ({ ok: false, message: "Desktop build required." }),
      load_report_files: async () => ({ ok: false, message: store.language === "en" ? "JSON report loading is available in the Desktop build." : "Загрузка JSON-отчётов доступна в Desktop-версии." }),
      get_maintenance_info: async () => ({ version: { version: "1.2.0-web", github_repo: "rwrrr1977-rgb/mw4-aim-telemetry" }, stats: { reports_count: 0, reports_mb: 0, backup_exists: false, backup_mb: 0, tmp_mb: 0, pycache_mb: 0 }, app_dir: "GitHub Pages (Web)" }),
    },
  };
})();
