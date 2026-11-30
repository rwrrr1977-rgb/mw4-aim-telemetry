/* ==========================================================================
   Leica Graphite + Nothing OS + Teenage Engineering Controller (`web/app.js`)
   Call of Duty: MW4 (2026) / Warzone Sensitivity & Aim Telemetry
   ========================================================================== */

(() => {
  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview.api;

  const state = {
    lang: "en",
    currentView: "profile",
    games: [],
    gameState: null,
    hwState: null,
    advisorPayload: null,
    selectedEpisodeId: null,
    calMeasuring: false,
    calTimer: null,
    lastTrueDpi: null,
    lastConvSens: "",
    barChart: null,
    trajChart: null,
    selects: {},
    matchLog: [],
    pendingMatchClip: null,
    vizMode: "overshoot",
    vizEpisode: null,
    vizRaf: null,
    vizStartTs: 0,
    backendDetected: false,
    calcMode: "pro",
    qsFeel: "over",
    qsRecSens: null,
    qsRecAds: null,
  };

  function t(key) {
    const dict = window.I18N || {};
    return (dict[state.lang] && dict[state.lang][key]) || (dict.en && dict.en[key]) || key;
  }

  function applyLanguage(lang) {
    state.lang = lang === "ru" ? "ru" : "en";
    document.documentElement.lang = state.lang;
    document.querySelectorAll("#seg-lang .chip-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-lang") === state.lang);
    });
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.getAttribute("data-i18n");
      if (k) el.textContent = t(k);
    });
    document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
      const k = el.getAttribute("data-i18n-ph");
      if (k) el.placeholder = t(k);
    });
    document.querySelectorAll("[data-i18n-html]").forEach((el) => {
      const k = el.getAttribute("data-i18n-html");
      if (k) el.innerHTML = t(k);
    });

    // Update localized dropdown option labels
    if (state.selects["cs-conv-method"]) {
      const cur = state.selects["cs-conv-method"].getValue();
      state.selects["cs-conv-method"].setOptions([
        { value: "360_distance", label: t("conv_m_360") },
        { value: "mdv_0", label: t("conv_m_mdv0") },
        { value: "mdv_100", label: t("conv_m_mdv100") },
        { value: "mdv_custom", label: t("conv_m_custom") },
      ], cur);
    }
    if (state.selects["cs-cal-axis"]) {
      const cur = state.selects["cs-cal-axis"].getValue();
      state.selects["cs-cal-axis"].setOptions([
        { value: "X", label: t("axis_x") },
        { value: "Y", label: t("axis_y") },
        { value: "XY", label: t("axis_xy") },
      ], cur);
    }
    if (!state.calMeasuring && !state.lastTrueDpi) {
      $("dpi-ring-val").textContent = t("ring_start");
      $("dpi-ring-sub").textContent = t("ring_sub_start");
      $("cal-state-lbl").textContent = t("cal_idle");
    }

    // Update active window title
    const activeBtn = document.querySelector(`.rail-btn[data-view="${state.currentView}"]`);
    if (activeBtn) {
      const titleKey = activeBtn.getAttribute("data-title-key");
      const title = titleKey ? t(titleKey) : activeBtn.getAttribute("data-title") || "01 // Profile & Desk";
      document.title = title;
      if (window.pywebview && window.pywebview.api && window.pywebview.api.set_window_title) {
        try { api().set_window_title(title); } catch (_) {}
      }
    }
  }

  // ---- Zero-CPU Idle Visibility Handler (<1% CPU/GPU when minimized/hidden) ----
  document.addEventListener("visibilitychange", () => {
    document.body.classList.toggle("app-paused", document.hidden);
    if (document.hidden) stopFlickViz();
    else if (state.currentView === "advisor") startFlickViz();
  });

  // ---- Toast ----
  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2300);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function copyText(val) {
    const text = String(val);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => showToast(`${t("toast_copied")}: ${text}`)).catch(() => fallbackCopy(text));
    } else {
      fallbackCopy(text);
    }
  }

  function fallbackCopy(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast(`${t("toast_copied")}: ${text}`);
  }

  // =========================================================================
  // CUSTOM STYLED DROPDOWN
  // =========================================================================
  function createSelect(containerId, options, initialVal, onChange) {
    const host = $(containerId);
    if (!host) return null;
    const wrap = document.createElement("div");
    wrap.className = "cselect";
    wrap.innerHTML = `
      <button type="button" class="cselect-btn"><span class="cselect-txt"></span></button>
      <svg class="cselect-chevron" width="12" height="12" viewBox="0 0 12 12" fill="none">
        <path d="M2.5 4.25L6 7.75L9.5 4.25" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <div class="cselect-menu"></div>
    `;
    host.innerHTML = "";
    host.appendChild(wrap);

    const btn = wrap.querySelector(".cselect-btn");
    const txt = wrap.querySelector(".cselect-txt");
    const menu = wrap.querySelector(".cselect-menu");
    let currentVal = initialVal;
    let opts = options;

    function renderMenu() {
      menu.innerHTML = "";
      opts.forEach((o) => {
        const div = document.createElement("div");
        div.className = `cselect-opt ${String(o.value) === String(currentVal) ? "active" : ""}`;
        div.textContent = o.label;
        div.onclick = (e) => {
          e.stopPropagation();
          setValue(o.value, true);
          wrap.classList.remove("open");
        };
        menu.appendChild(div);
      });
      const found = opts.find((o) => String(o.value) === String(currentVal)) || opts[0];
      txt.textContent = found ? found.label : "—";
    }

    function setValue(val, trigger = false) {
      currentVal = val;
      renderMenu();
      if (trigger && onChange) onChange(currentVal);
    }

    function setOptions(newOpts, newVal) {
      opts = newOpts;
      if (newVal !== undefined) currentVal = newVal;
      renderMenu();
    }

    btn.onclick = (e) => {
      e.stopPropagation();
      const wasOpen = wrap.classList.contains("open");
      document.querySelectorAll(".cselect.open").forEach((c) => c.classList.remove("open"));
      if (!wasOpen) wrap.classList.add("open");
    };

    renderMenu();
    const ctrl = { getValue: () => currentVal, setValue, setOptions };
    state.selects[containerId] = ctrl;
    return ctrl;
  }

  window.addEventListener("click", () => {
    document.querySelectorAll(".cselect.open").forEach((c) => c.classList.remove("open"));
  });

  // =========================================================================
  // LEFT RAIL NAVIGATION
  // =========================================================================
  function switchView(name) {
    state.currentView = name;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    document.querySelectorAll(".rail-btn[data-view]").forEach((b) => b.classList.remove("active"));
    const target = $(`view-${name}`);
    const btn = document.querySelector(`.rail-btn[data-view="${name}"]`);
    if (target) target.classList.add("active");
    if (btn) {
      btn.classList.add("active");
      $("rail-active-idx").textContent = btn.getAttribute("data-idx") || "01 //";
      const titleKey = btn.getAttribute("data-title-key");
      const title = titleKey ? t(titleKey) : btn.getAttribute("data-title") || "01 // Profile & Desk";
      document.title = title;
      if (window.pywebview && window.pywebview.api && window.pywebview.api.set_window_title) {
        try { api().set_window_title(title); } catch (_) {}
      }
    }
    try {
      if (name === "calc" && state.games.length) recalcConverter();
      if (name === "vod" && !state.backendDetected && window.pywebview?.api?.detect_compute_backend) {
        state.backendDetected = true;
        api().detect_compute_backend().then((r) => { if (r && r.backend) updateBackendBadge(r.backend); }).catch(() => {});
      }
      if (name === "advisor") {
        if (state.advisorPayload) renderAdvisor(state.advisorPayload, false);
        updateVizBanner();
        startFlickViz();
      } else {
        stopFlickViz();
      }
    } catch (e) {
      console.error("switchView error:", e);
    }
  }

  function updateRailTelemetry() {
    if (state.gameState) {
      $("pill-dpi-lbl").textContent = state.gameState.is_true_dpi ? "True DPI" : "DPI";
      $("pill-dpi-txt").textContent = `${state.gameState.effective_dpi.toFixed(1)}`;
    }
  }

  function updateBackendBadge(backend) {
    const el = $("pill-backend-txt");
    const isCuda = String(backend || "").toUpperCase().includes("CUDA");
    el.textContent = isCuda ? "CUDA" : String(backend || "CPU");
    el.classList.toggle("red", isCuda);
  }

  // =========================================================================
  // 01 // PROFILE, ERGONOMICS & HARDWARE
  // =========================================================================
  function renderHardwareState(hs) {
    state.hwState = hs;
    const hw = hs.profile;
    const d = hs.derived;

    $("hw-dpix").value = hw.mouse.dpi_x;
    $("hw-tdpix").value = hw.mouse.true_dpi_x ?? "";
    if (state.selects["cs-hw-polling"]) state.selects["cs-hw-polling"].setValue(String(hw.mouse.polling_hz), false);
    if (state.selects["cs-hw-accel"]) state.selects["cs-hw-accel"].setValue(hw.mouse.external_accel, false);
    $("hw-msync").checked = !!hw.mouse.motion_sync;
    $("hw-asnap").checked = !!hw.mouse.angle_snapping;
    $("hw-ripple").checked = !!hw.mouse.ripple_control;

    const wCls = hw.mouse_weight_class || "ultralight";
    const pSurf = hw.pad_surface_type || "speed_glass";
    document.querySelectorAll("#seg-weight-class .chip-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-val") === wCls);
    });
    document.querySelectorAll("#seg-pad-surface .chip-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-val") === pSurf);
    });

    // Ergonomics: Grip, Finger Layout, Desk Space
    const grip = hw.grip_type || "claw";
    const layout = hw.finger_layout || "1-2-2";
    const space = Number(hw.space_cm || hw.surface.width_cm || 45);
    $("hw-space-cm").value = space;
    $("prof-kpi-space").textContent = `${space.toFixed(0)} ${t("unit_cm")}`;
    $("ergo-summary-badge").textContent = `${grip.toUpperCase()} · ${layout} · ${space.toFixed(0)} ${t("unit_cm").toUpperCase()}`;

    document.querySelectorAll("#grip-selector .visual-choice").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-grip") === grip);
    });
    document.querySelectorAll("#layout-selector .visual-choice").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-layout") === layout);
    });
    document.querySelectorAll("#space-chips .chip-btn").forEach((b) => {
      const sv = parseFloat(b.getAttribute("data-space"));
      b.classList.toggle("active", Math.abs(space - sv) < 2.5);
    });

    // KPI & Derived
    $("hw-ctrl-idx").textContent = d.surface_control_index.toFixed(2);
    $("hw-step-lbl").textContent = `${t("step_prefix")}: ${d.step_min_pct}–${d.step_max_pct}%`;
    $("hw-jitter-lbl").textContent = `${t("jitter_prefix")}: ${d.jitter_tolerance_multiplier.toFixed(2)}×`;
    const devStr = d.dpi_deviation_x !== null ? `${d.dpi_deviation_x >= 0 ? "+" : ""}${d.dpi_deviation_x.toFixed(1)}%` : t("uncalibrated");
    $("hw-dpi-dev-lbl").textContent = `${t("dev_prefix")}: ${devStr}`;
    $("prof-kpi-dpi-lbl").textContent = hw.mouse.true_dpi_x ? "True DPI" : (state.lang === "en" ? "Nominal DPI" : "Номинал DPI");
    $("prof-kpi-dpi").textContent = `${d.effective_dpi_x.toFixed(0)}`;
    $("prof-kpi-dpi-dev").textContent = hw.mouse.true_dpi_x ? devStr : t("fallback_nom");

    const warnBox = $("hw-warnings-box");
    if (d.warnings && d.warnings.length) {
      warnBox.className = "callout red";
      warnBox.innerHTML = d.warnings.map((w) => `• ${escapeHtml(w)}`).join("<br/>");
    } else {
      warnBox.className = "callout";
      warnBox.textContent = t("hw_ok");
    }
  }

  async function pushHardware(extra = {}) {
    const dpiVal = parseInt($("hw-dpix").value, 10) || 1600;
    const tdpiVal = $("hw-tdpix").value ? parseFloat($("hw-tdpix").value) : null;
    const payload = {
      mouse: {
        dpi_x: dpiVal,
        dpi_y: dpiVal,
        true_dpi_x: tdpiVal,
        true_dpi_y: tdpiVal,
        polling_hz: parseInt(state.selects["cs-hw-polling"].getValue(), 10) || 1000,
        external_accel: state.selects["cs-hw-accel"].getValue(),
        motion_sync: $("hw-msync").checked,
        angle_snapping: $("hw-asnap").checked,
        ripple_control: $("hw-ripple").checked,
      },
      space_cm: parseFloat($("hw-space-cm").value) || 45,
      ...extra,
    };
    const res = await api().update_hardware_profile(payload);
    renderHardwareState(res.hardware_state);
    renderGameState(res.game_state);
  }

  // =========================================================================
  // 02 // MW4 CALCULATOR, ZOOM SLOTS & PRESET HISTORY
  // =========================================================================
  function renderGameState(gs) {
    state.gameState = gs;
    const p = gs.preset;
    const prof = gs.profile;
    const m = gs.metrics;

    if (state.selects["cs-game-select"]) state.selects["cs-game-select"].setValue(gs.active_game_id, false);
    $("game-engine-meta").textContent = `${p.name} · ${p.engine} · yaw ${p.yaw} · ${p.fov_type}`;

    // KPIs (both Profile tab & Calc tab)
    $("kpi-cm360").textContent = `${m.cm_per_360.toFixed(2)}`;
    $("kpi-cm180").textContent = `${m.cm_per_180.toFixed(2)}`;
    $("kpi-edpi").textContent = m.edpi.toFixed(0);
    $("kpi-vfov").textContent = `${m.vfov.toFixed(1)}°`;
    $("kpi-hfov").textContent = `16:9 · ${m.hfov_16_9.toFixed(1)}°`;

    $("prof-kpi-cm360").textContent = `${m.cm_per_360.toFixed(1)}`;
    $("prof-kpi-cm180").textContent = `180°: ${m.cm_per_180.toFixed(1)} ${t("unit_cm")}`;

    // Ergonomics Corridor Banner on Profile tab
    if (m.ergonomics) {
      const e = m.ergonomics;
      $("prof-kpi-corridor").textContent = `${t("corridor_prefix")} ${e.corridor_min_cm.toFixed(0)}–${e.corridor_max_cm.toFixed(0)} ${t("unit_cm")}`;
      const banner = $("ergo-corridor-banner");
      banner.textContent = e.message;
      banner.className = `callout ${e.status === "optimal" ? "" : "red"}`;
    }

    // Inputs
    $("chk-use-true-dpi").checked = !!gs.use_true_dpi;
    $("in-dpi").value = gs.effective_dpi;
    $("in-dpi").disabled = !!gs.use_true_dpi;
    $("lbl-sens").textContent = p.sens_unit === "percent" ? `${t("lbl_hip_sens")} (%)` : t("lbl_hip_sens");
    $("in-sens").value = prof.sensitivity;
    $("in-fov").min = p.fov_min; $("in-fov").max = p.fov_max; $("in-fov").value = prof.fov; $("in-fov").disabled = !!p.fov_locked;
    $("sl-fov").min = p.fov_min; $("sl-fov").max = p.fov_max; $("sl-fov").value = prof.fov; $("sl-fov").disabled = !!p.fov_locked;

    // MW4 ADS Modes
    const fovMode = prof.ads_fov_mode || "affected";
    const sensType = prof.ads_sens_type || "relative";
    const timing = prof.ads_transition_timing || "gradual";
    const opticPos = prof.optic_position || "far";
    const mdc = Number(prof.mdv_coeff ?? 1.33);

    document.querySelectorAll("#seg-ads-fov .chip-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-val") === fovMode));
    document.querySelectorAll("#seg-ads-type .chip-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-val") === sensType));
    document.querySelectorAll("#seg-ads-timing .chip-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-val") === timing));
    document.querySelectorAll("#seg-optic-pos .chip-btn").forEach((b) => b.classList.toggle("active", b.getAttribute("data-val") === opticPos));

    $("in-mdv").value = mdc.toFixed(2);
    $("in-mdv").disabled = sensType === "legacy";
    document.querySelectorAll("#mdc-chips .chip-btn").forEach((b) => {
      b.disabled = sensType === "legacy";
      b.classList.toggle("active", sensType !== "legacy" && Math.abs(parseFloat(b.getAttribute("data-mdc")) - mdc) < 0.02);
    });

    const mdcNote = $("mdc-mode-note");
    const opticNote = t(`optic_note_${opticPos}`);
    if (sensType === "legacy") {
      mdcNote.className = "callout red";
      mdcNote.textContent = `${t("mdc_legacy_note")} · ${opticNote}.`;
    } else {
      mdcNote.className = "callout";
      const mdcDesc = mdc === 0 ? t("mdc_desc_0") : mdc <= 1.35 ? t("mdc_desc_133") : mdc <= 1.80 ? t("mdc_desc_178") : t("mdc_desc_hi");
      const transLbl = state.lang === "en" ? "Transition" : "Переход";
      mdcNote.textContent = `Relative · MDC ${mdc.toFixed(2)} (${mdcDesc}) · ${transLbl}: ${timing} · ${opticNote}.`;
    }

    if (prof.custom_onnx_path) {
      const parts = prof.custom_onnx_path.split(/[\\/]/);
      $("btn-choose-onnx").textContent = parts[parts.length - 1];
      $("btn-choose-onnx").title = prof.custom_onnx_path;
    } else {
      $("btn-choose-onnx").textContent = "models/yolo11n.onnx";
      $("btn-choose-onnx").title = "";
    }

    renderZoomTable(gs.zoom_table, p.ads_decimals);
    renderPresetHistory(gs.preset_history || []);
    updateRailTelemetry();
    recalcConverter();
    updateQuickSetup();
  }

  function setCalcMode(mode) {
    state.calcMode = mode === "quick" ? "quick" : "pro";
    document.querySelectorAll("#seg-calc-mode .chip-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-cmode") === state.calcMode);
    });
    const qsCard = $("quick-setup-card");
    const proWrap = $("pro-calc-wrap");
    if (qsCard) qsCard.style.display = state.calcMode === "quick" ? "flex" : "none";
    if (proWrap) proWrap.style.display = state.calcMode === "quick" ? "none" : "flex";
    if (state.calcMode === "quick") updateQuickSetup();
  }

  function updateQuickSetup() {
    if (!state.gameState) return;
    const gs = state.gameState;
    const p = gs.preset;
    const prof = gs.profile;
    const stepPct = state.hwState?.derived?.step_min_pct ? (state.hwState.derived.step_min_pct + 1.5) : 5.0;
    const curSens = Number(prof.sensitivity);
    const dec = p.sens_decimals ?? 2;
    const adsDec = p.ads_decimals ?? 2;
    const unit = p.sens_unit === "percent" ? "%" : "";

    if ($("qs-dpi") && document.activeElement !== $("qs-dpi")) $("qs-dpi").value = Math.round(gs.effective_dpi);
    if ($("qs-sens") && document.activeElement !== $("qs-sens")) $("qs-sens").value = curSens;
    if ($("qs-cm-badge")) $("qs-cm-badge").textContent = `${gs.metrics.cm_per_360.toFixed(1)} ${t("unit_cm360")}`;

    const adsRow = (gs.zoom_table || []).find((z) => z.zoom_factor > 1.0);
    const baseAds = adsRow ? Number(adsRow.mdc_recommended_multiplier) : 0.92;
    let recSens = curSens;
    let recAds = baseAds;
    let hintKey = "qs_res_good";
    if (state.qsFeel === "over") {
      recSens = Number((curSens * (1 - stepPct / 100)).toFixed(dec));
      recAds = Number(Math.max(0.5, baseAds * 0.96).toFixed(adsDec));
      hintKey = "qs_res_over";
    } else if (state.qsFeel === "under") {
      recSens = Number((curSens * (1 + stepPct / 100)).toFixed(dec));
      recAds = Number(Math.min(1.5, baseAds * 1.04).toFixed(adsDec));
      hintKey = "qs_res_under";
    }
    state.qsRecSens = recSens;
    state.qsRecAds = recAds;
    if ($("qs-result-hint")) $("qs-result-hint").textContent = t(hintKey);
    if ($("qs-result-vals")) {
      const adsLbl = adsRow ? adsRow.label : "1x ADS";
      $("qs-result-vals").textContent = `Hipfire: ${recSens.toFixed(dec)}${unit}  ·  ${adsLbl}: ${recAds.toFixed(adsDec)}`;
    }
  }

  function renderZoomTable(rows, decimals = 2) {
    const tbody = $("zoom-tbody");
    tbody.innerHTML = "";
    rows.forEach((row) => {
      const isHip = row.zoom_factor <= 1.0;
      const tr = document.createElement("tr");
      const recStr = isHip ? "1.00" : Number(row.mdc_recommended_multiplier).toFixed(decimals);
      tr.innerHTML = `
        <td><input class="tbl-input" type="text" value="${escapeHtml(row.label)}" data-field="label" /></td>
        <td><input class="tbl-input" type="number" step="0.05" value="${row.zoom_factor}" data-field="zoom_factor" ${isHip ? "disabled" : ""}/></td>
        <td><input class="tbl-input" type="number" step="0.01" value="${Number(row.multiplier).toFixed(decimals)}" data-field="multiplier" ${isHip ? "disabled" : ""}/></td>
        <td class="num">${row.effective_vfov_deg.toFixed(1)}° / ${row.effective_hfov_deg.toFixed(1)}°</td>
        <td class="num" style="font-weight:600;">${row.cm_per_360.toFixed(1)} ${t("unit_cm")}</td>
        <td class="num" style="color:var(--text);">${row.legacy_mode ? `${recStr} (Legacy)` : recStr}</td>
        <td class="num"><button type="button" class="btn sm" data-copy-val="${Number(row.multiplier).toFixed(decimals)}" style="height:26px; padding:0 9px; font-size:11.5px;">${t("btn_copy")}</button></td>
      `;
      tr.querySelectorAll("input").forEach((inp) => inp.addEventListener("change", pushZoomTiers));
      tr.querySelector("[data-copy-val]").onclick = (ev) => copyText(ev.currentTarget.getAttribute("data-copy-val"));
      tbody.appendChild(tr);
    });
  }

  function collectZoomTiers() {
    const rows = [];
    $("zoom-tbody").querySelectorAll("tr").forEach((tr) => {
      rows.push({
        label: tr.querySelector('[data-field="label"]').value,
        zoom_factor: parseFloat(tr.querySelector('[data-field="zoom_factor"]').value) || 1.0,
        multiplier: parseFloat(tr.querySelector('[data-field="multiplier"]').value) || 1.0,
      });
    });
    return rows;
  }

  async function pushGameProfile(extra = {}) {
    const res = await api().update_game_profile({
      use_true_dpi: $("chk-use-true-dpi").checked,
      dpi: parseFloat($("in-dpi").value) || 1600,
      sensitivity: parseFloat($("in-sens").value) || 2.9,
      fov: parseFloat($("in-fov").value) || 120,
      mdv_coeff: parseFloat($("in-mdv").value) || 0,
      ...extra,
    });
    renderGameState(res);
  }

  async function pushZoomTiers() {
    renderGameState(await api().update_zoom_tiers(collectZoomTiers()));
  }

  function renderPresetHistory(list) {
    $("history-count-lbl").textContent = `${list.length} ${state.lang === "en" ? "saved" : "сохр."}`;
    const host = $("preset-history-list");
    host.innerHTML = "";
    if (!list.length) {
      host.innerHTML = `<div class="sub-meta" style="padding:10px 0;">${escapeHtml(t("history_empty"))}</div>`;
      return;
    }
    list.forEach((snap) => {
      const p = snap.profile || {};
      const div = document.createElement("div");
      div.className = "history-item";
      div.innerHTML = `
        <div class="history-item-meta">
          <span class="history-item-name">${escapeHtml(snap.name)}</span>
          <span class="history-item-sub">Sens ${p.sensitivity} · FOV ${p.fov} · MDC ${Number(p.mdv_coeff ?? 1.33).toFixed(2)} · ${snap.created_at || ""}</span>
        </div>
        <div style="display:flex; gap:6px; flex-shrink:0;">
          <button type="button" class="btn sm" data-restore="${snap.id}" style="height:26px; padding:0 8px; font-size:11.5px;">${t("btn_restore")}</button>
          <button type="button" class="btn sm" data-del="${snap.id}" style="height:26px; width:26px; padding:0; font-size:13px;">×</button>
        </div>
      `;
      div.querySelector("[data-restore]").onclick = async () => {
        const r = await api().restore_preset_snapshot(snap.id);
        if (r.ok) {
          renderHardwareState(r.hardware_state);
          renderGameState(r.game_state);
          showToast(`${t("toast_snap_restored")}: ${snap.name}`);
        }
      };
      div.querySelector("[data-del]").onclick = async () => {
        const r = await api().delete_preset_snapshot(snap.id);
        if (r.ok) renderGameState(r.game_state);
      };
      host.appendChild(div);
    });
  }

  async function recalcConverter() {
    if (!state.gameState || !state.selects["cs-conv-dst"] || !state.selects["cs-conv-method"]) return;
    const gs = state.gameState;
    const dstId = state.selects["cs-conv-dst"].getValue();
    const method = state.selects["cs-conv-method"].getValue();
    const dstGame = state.games.find((g) => g.id === dstId) || state.games[0];
    const res = await api().convert_sensitivity_live({
      src_game_id: gs.active_game_id,
      dst_game_id: dstId,
      src_dpi: gs.effective_dpi,
      dst_dpi: gs.effective_dpi,
      src_sens: gs.profile.sensitivity,
      src_fov: gs.profile.fov,
      dst_fov: dstGame ? dstGame.default_fov : 100,
      method,
      mdv_percent: Number(gs.profile.mdv_coeff ?? 1.33) * 100.0,
    });
    const unit = res.dst_sens_unit === "percent" ? "%" : "";
    state.lastConvSens = `${res.converted_sens}${unit}`;
    $("conv-result-sens").textContent = state.lastConvSens;
    $("conv-result-cm").textContent = `${res.src_cm360.toFixed(2)} ${t("unit_cm360")} → ${res.dst_cm360.toFixed(2)} ${t("unit_cm360")} (VFOV ${res.src_vfov}° → ${res.dst_vfov}°)`;
  }

  // =========================================================================
  // 03 // TRUE DPI CALIBRATOR (Win32 Raw Input)
  // =========================================================================
  function renderHzBar(hz) {
    const bar = $("hz-dots-bar");
    if (!bar) return;
    const total = 24;
    const ratio = Math.min(1, hz / 4000);
    const active = Math.round(ratio * total);
    if (bar.childElementCount !== total) {
      bar.innerHTML = "";
      for (let i = 0; i < total; i++) {
        const dot = document.createElement("span");
        dot.className = "hz-dot";
        bar.appendChild(dot);
      }
    }
    Array.from(bar.children).forEach((d, idx) => {
      d.className = `hz-dot ${idx < active ? (idx >= total - 4 ? "red" : "on") : ""}`;
    });
  }

  function renderCalSnapshot(snap) {
    $("cal-counts").textContent = String(snap.counts);
    $("cal-hz-lbl").textContent = `${Math.round(snap.polling_hz_est)} Hz`;
    renderHzBar(snap.polling_hz_est);
    if (snap.true_dpi && snap.true_dpi > 0) {
      state.lastTrueDpi = snap.true_dpi;
      $("dpi-ring-val").textContent = snap.true_dpi.toFixed(1);
      $("dpi-ring-sub").textContent = state.calMeasuring ? t("ring_sub_stop") : "True DPI";
      $("btn-apply-dpi").disabled = state.calMeasuring;
    } else if (!state.calMeasuring) {
      $("dpi-ring-val").textContent = t("ring_start");
      $("dpi-ring-sub").textContent = t("ring_sub_start");
    }
    if (snap.deviation_pct !== null && snap.deviation_pct !== undefined) {
      const sign = snap.deviation_pct >= 0 ? "+" : "";
      $("cal-dev").textContent = `${sign}${snap.deviation_pct.toFixed(2)}%`;
    } else {
      $("cal-dev").textContent = "—";
    }
  }

  async function startDpiCal() {
    state.calMeasuring = true;
    state.lastTrueDpi = null;
    $("dpi-ring-btn").classList.add("measuring");
    $("dpi-ring-val").textContent = "0";
    $("dpi-ring-sub").textContent = t("ring_sub_stop");
    $("cal-state-lbl").textContent = t("cal_running");
    $("btn-apply-dpi").disabled = true;
    await api().start_dpi_calibration();
    state.calTimer = setInterval(async () => {
      if (!state.calMeasuring) return;
      const snap = await api().poll_dpi_calibration(parseFloat($("cal-dist").value) || 20, state.selects["cs-cal-axis"].getValue());
      renderCalSnapshot(snap);
    }, 60);
  }

  async function stopDpiCal() {
    if (!state.calMeasuring) return;
    state.calMeasuring = false;
    clearInterval(state.calTimer);
    $("dpi-ring-btn").classList.remove("measuring");
    const snap = await api().stop_dpi_calibration(parseFloat($("cal-dist").value) || 20, state.selects["cs-cal-axis"].getValue());
    renderCalSnapshot(snap);
    $("cal-state-lbl").textContent = snap.true_dpi ? `${t("cal_done")} ${snap.true_dpi.toFixed(1)}` : t("cal_stopped");
  }

  window.addEventListener("keydown", (e) => {
    if (state.currentView !== "dpi" || e.code !== "Space") return;
    if (document.activeElement && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
    e.preventDefault();
    if (state.calMeasuring) stopDpiCal();
    else startDpiCal();
  });

  // =========================================================================
  // 04 // VOD ANALYSIS
  // =========================================================================
  function renderVodMeta(res) {
    const m = res.metadata;
    $("vod-file-name").textContent = m.filename;
    $("vod-res").textContent = `${m.width}×${m.height}`;
    $("vod-fps").textContent = `${m.fps.toFixed(1)}`;
    $("vod-dur").textContent = `${m.duration_sec.toFixed(1)} ${t("unit_sec")}`;
    $("vod-codec").textContent = m.codec || "—";
    $("vod-vfr").textContent = m.is_vfr ? "VFR" : "CFR";
    $("vod-size").textContent = `${m.frame_count}`;
    if (res.preview_url) {
      $("vod-preview-box").innerHTML = `<img src="${res.preview_url}" alt="Preview"/>`;
    }
    const wb = $("vod-warn-box");
    if (m.warnings && m.warnings.length) {
      wb.className = "callout red";
      wb.innerHTML = m.warnings.map((w) => `• ${escapeHtml(w)}`).join("<br/>");
    } else {
      wb.className = "callout";
      wb.textContent = t("vod_meta_ok");
    }
    $("btn-start-cv").disabled = false;
    $("cv-status-txt").textContent = `${state.lang === "en" ? "Ready to analyze" : "Готов к анализу"}: ${m.filename}`;
  }

  window.__athenaDispatch = (eventName, payload) => {
    const en = state.lang === "en";
    if (eventName === "cv_progress") {
      const pct = Math.min(100, Math.max(0, Math.round(payload.percent || 0)));
      $("cv-progress-fill").style.width = `${pct}%`;
      $("cv-speed-lbl").textContent = `${pct}% · ${Number(payload.processing_fps || 0).toFixed(1)} FPS`;
      $("cv-status-txt").textContent = `${payload.stage || "CV"} · ${payload.backend || "CPU"} · ${en ? "episodes" : "эпизодов"}: ${payload.episodes_found || 0}`;
    } else if (eventName === "cv_finished" || eventName === "analysis_finished") {
      $("btn-start-cv").disabled = false;
      $("btn-choose-vod").disabled = false;
      $("btn-cancel-cv").disabled = true;
      $("cv-progress-fill").style.width = "100%";
      $("cv-speed-lbl").textContent = "DONE";
      $("cv-status-txt").textContent = en
        ? `Done: ${payload.episodes_count || 0} episodes detected.`
        : `Готово: найдено ${payload.episodes_count || 0} эпизодов.`;
      if (Array.isArray(payload.match_log)) renderMatchLog(payload.match_log);
      if (payload.advisor) {
        renderAdvisor(payload.advisor, true);
        switchView("advisor");
        showToast(t("toast_cv_done"));
      }
    } else if (eventName === "cv_error" || eventName === "analysis_failed") {
      $("btn-start-cv").disabled = false;
      $("btn-choose-vod").disabled = false;
      $("btn-cancel-cv").disabled = true;
      $("cv-speed-lbl").textContent = "ERR";
      $("cv-status-txt").textContent = payload.message || (en ? "Analysis error" : "Ошибка анализа");
      showToast(payload.message || (en ? "CV analysis error" : "Ошибка CV-анализа"));
    }
  };

  // =========================================================================
  // 05 // ADVISOR REPORT (MW4 ADS Phases + 1-3-1 Adaptation + Inspector)
  // =========================================================================
  function renderAdvisor(payload, resetSelect = false) {
    state.advisorPayload = payload;
    const rep = payload.report;

    $("adv-empty-state").style.display = "none";
    $("adv-content").style.display = "flex";
    $("btn-export-md").disabled = false;
    $("btn-export-json").disabled = false;
    $("btn-apply-rec").disabled = false;

    const en = state.lang === "en";
    $("adv-session-meta").textContent = en
      ? `${rep.game_name} · reports: ${rep.reports_merged} · episodes: ${rep.total_episodes}`
      : `${rep.game_name} · отчётов: ${rep.reports_merged} · эпизодов: ${rep.total_episodes}`;
    $("adv-dpi-meta").textContent = `DPI: ${rep.dpi_used} · Hipfire: ${rep.current_hipfire_cm360} → ${rep.recommended_hipfire_cm360} ${t("unit_cm360")}`;

    // Primary Verdict Card
    $("adv-primary-lbl").textContent = rep.primary_label;
    $("adv-primary-rec").textContent = rep.primary_recommended_display;
    $("adv-primary-sub").textContent = rep.primary_recommended_sub;
    $("adv-headline").textContent = rep.headline;
    $("adv-conf-badge").textContent = rep.overall_confidence;
    $("btn-copy-primary").onclick = () => copyText(rep.primary_copy_value);

    // MW4 3-Phase ADS Breakdown
    const ph = rep.ads_phase_summary || {};
    $("phase-in-val").textContent = ph.ads_episodes ? `${ph.ads_in_avg_err_deg || 0}°` : "—";
    $("phase-in-sub").textContent = ph.ads_episodes
      ? (en
          ? `overshoots: ${ph.ads_in_overshoots || 0} · undershoots: ${ph.ads_in_undershoots || 0}`
          : `перелётов: ${ph.ads_in_overshoots || 0} · недолётов: ${ph.ads_in_undershoots || 0}`)
      : t("phase_in_empty");
    $("phase-hold-val").textContent = ph.ads_episodes ? `${ph.ads_hold_avg_err_deg || 0}°` : "—";
    $("phase-hold-sub").textContent = ph.ads_episodes
      ? `${en ? "tracking jitter" : "джиттер ведения"}: ${ph.ads_hold_avg_jitter_dps || 0}${t("unit_dps")}`
      : t("phase_in_empty");
    $("phase-out-val").textContent = ph.ads_episodes ? `${ph.ads_out_errors || 0} ${en ? "glitches" : "сбоев"}` : "—";
    $("phase-out-sub").textContent = ph.ads_episodes
      ? `${en ? "avg exit peak" : "ср. пик выхода"}: ${ph.ads_out_avg_err_deg || 0}°`
      : t("phase_in_empty");

    // Timing, 1-3-1 Adaptation & Ergonomics Notes
    const tHost = $("adv-timing-notes");
    tHost.innerHTML = "";
    (rep.timing_notes || []).forEach((n) => {
      const div = document.createElement("div");
      div.className = "callout";
      div.textContent = n;
      tHost.appendChild(div);
    });
    const adaptEl = $("adv-adapt-note");
    if (rep.adaptation_note) {
      adaptEl.style.display = "block";
      adaptEl.textContent = rep.adaptation_note;
    } else {
      adaptEl.style.display = "none";
    }
    $("adv-ergo-note").textContent = rep.ergonomics_note || (en ? "Ergonomics within optimal corridor." : "Эргономика в норме.");

    // Per-Slot Ready MW4 Values Table
    const stBody = $("adv-slots-tbody");
    stBody.innerHTML = "";
    rep.slot_recommendations.forEach((s) => {
      const tr = document.createElement("tr");
      const badgeCls = s.status === "lower_sens" ? "over" : s.status === "raise_sens" ? "under" : "clean";
      tr.innerHTML = `
        <td style="font-weight:600;">${escapeHtml(s.setting_name)}</td>
        <td><span class="vbadge ${badgeCls}">${escapeHtml(s.recommended_display)}</span> <span class="sub-meta mono" style="margin-left:4px;">${t("instead_of")} ${escapeHtml(s.current_display)}</span></td>
        <td class="num">${s.recommended_cm360.toFixed(1)} ${t("unit_cm")}</td>
        <td class="num">${s.flicks_count}</td>
        <td class="num">${s.overshoot_rate.toFixed(0)}% / ${s.undershoot_rate.toFixed(0)}%</td>
        <td style="font-size:12.5px; color:var(--steel);">${escapeHtml(s.reason)}</td>
        <td class="num"><button type="button" class="btn sm" data-copy-slot="${escapeHtml(s.recommended_display.replace('%', ''))}" style="height:26px; padding:0 9px; font-size:11.5px;">${t("btn_copy_short")}</button></td>
      `;
      tr.querySelector("[data-copy-slot]").onclick = (ev) => copyText(ev.currentTarget.getAttribute("data-copy-slot"));
      stBody.appendChild(tr);
    });

    renderBarChart(rep.slot_recommendations);

    // Scope dropdown
    const scopes = Array.from(new Set(payload.all_episodes.map((e) => (e.mode === "Hipfire" ? "Hipfire" : `ADS · ${e.zoom_tier}`))));
    const scopeOpts = [{ value: "ALL", label: t("scope_all") }, ...scopes.map((s) => ({ value: s, label: s }))];
    if (state.selects["cs-adv-scope"]) {
      state.selects["cs-adv-scope"].setOptions(scopeOpts, resetSelect ? "ALL" : undefined);
    }
    renderEpisodeTable();
  }

  function renderBarChart(slots) {
    const ctx = $("chart-bars");
    if (!ctx || typeof Chart === "undefined") return;
    if (state.barChart) state.barChart.destroy();
    state.barChart = new Chart(ctx, {
      type: "bar",
      data: {
        labels: slots.map((s) => s.bucket_name),
        datasets: [
          { label: t("chart_over"), data: slots.map((s) => s.overshoot_rate), backgroundColor: "rgba(224, 62, 54, 0.78)", borderRadius: 5 },
          { label: t("chart_under"), data: slots.map((s) => s.undershoot_rate), backgroundColor: "rgba(154, 161, 174, 0.55)", borderRadius: 5 },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { labels: { color: "#9AA1AE", font: { family: "Onest", size: 12 } } } },
        scales: {
          y: { max: 100, grid: { color: "rgba(255,255,255,0.05)" }, ticks: { color: "#9AA1AE", font: { family: "IBM Plex Mono" }, callback: (v) => `${v}%` } },
          x: { grid: { display: false }, ticks: { color: "#9AA1AE", font: { family: "Onest", size: 11 } } },
        },
      },
    });
  }

  function renderTrajectoryChart(ep) {
    const ctx = $("chart-traj");
    if (!ctx || typeof Chart === "undefined") return;
    if (state.trajChart) state.trajChart.destroy();
    const labels = ep.timestamps_sec.map((ts) => `${ts.toFixed(2)}${t("unit_sec")}`);
    state.trajChart = new Chart(ctx, {
      type: "line",
      data: {
        labels,
        datasets: [{
          label: t("chart_err_x"),
          data: ep.error_x_deg,
          borderColor: "#ECEEF2",
          backgroundColor: "rgba(224, 62, 54, 0.14)",
          fill: true, borderWidth: 2, tension: 0.24, pointRadius: 2, pointBackgroundColor: "#E03E36",
        }],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { labels: { color: "#9AA1AE", font: { family: "Onest", size: 12 } } } },
        scales: {
          y: { grid: { color: "rgba(255,255,255,0.05)" }, ticks: { color: "#9AA1AE", font: { family: "IBM Plex Mono" }, callback: (v) => `${v}°` } },
          x: { grid: { color: "rgba(255,255,255,0.03)" }, ticks: { color: "#9AA1AE", font: { family: "IBM Plex Mono" }, maxTicksLimit: 8 } },
        },
      },
    });
  }

  function renderEpisodeTable() {
    const payload = state.advisorPayload;
    if (!payload) return;
    const flt = state.selects["cs-adv-scope"] ? state.selects["cs-adv-scope"].getValue() : "ALL";
    const excluded = new Set(payload.excluded_ids || []);
    const eps = payload.all_episodes.filter((e) => {
      const sc = e.mode === "Hipfire" ? "Hipfire" : `ADS · ${e.zoom_tier}`;
      return flt === "ALL" || sc === flt;
    });

    const tbody = $("adv-ep-tbody");
    tbody.innerHTML = "";
    eps.forEach((ep) => {
      const tr = document.createElement("tr");
      if (ep.episode_id === state.selectedEpisodeId) tr.classList.add("selected");
      const sc = ep.mode === "Hipfire" ? "Hipfire" : `ADS · ${ep.zoom_tier}`;
      const maxErr = ep.error_x_deg.length ? Math.max(...ep.error_x_deg.map((v) => Math.abs(v))) : 0;
      const micro = ep.micro_adjustment_ms !== null ? `${Math.round(ep.micro_adjustment_ms)} ${t("unit_ms")}` : "—";
      const clsMap = { overshoot: "over", undershoot: "under", clean: "clean", tracking: "track" };
      const checked = !excluded.has(ep.episode_id) ? "checked" : "";

      tr.innerHTML = `
        <td><label class="toggle" style="width:34px; height:18px;"><input type="checkbox" data-ep-chk="${ep.episode_id}" ${checked}/><span class="toggle-slider"></span></label></td>
        <td class="num">${ep.episode_id}</td>
        <td class="num">${ep.start_sec.toFixed(1)}–${ep.end_sec.toFixed(1)}${t("unit_sec")}</td>
        <td>${escapeHtml(sc)}</td>
        <td><span class="vbadge ${clsMap[ep.classification] || "track"}">${ep.classification}</span></td>
        <td class="num">${maxErr.toFixed(1)}°</td>
        <td class="num">${Math.round(ep.smoothness_score)}</td>
        <td class="num">${micro}</td>
      `;
      tr.onclick = (ev) => {
        if (ev.target.closest(".toggle")) return;
        tbody.querySelectorAll("tr").forEach((r) => r.classList.remove("selected"));
        tr.classList.add("selected");
        selectEpisode(ep);
      };
      tr.querySelector(`[data-ep-chk="${ep.episode_id}"]`).onchange = async (ev) => {
        const res = await api().toggle_episode_exclusion(ep.episode_id, ev.target.checked);
        if (res.advisor) renderAdvisor(res.advisor, false);
      };
      tbody.appendChild(tr);
    });

    if (eps.length && !eps.some((e) => e.episode_id === state.selectedEpisodeId)) {
      selectEpisode(eps[0]);
      if (tbody.firstChild) tbody.firstChild.classList.add("selected");
    }
  }

  function selectEpisode(ep) {
    state.selectedEpisodeId = ep.episode_id;
    state.vizEpisode = ep;
    updateVizBanner();
    renderTrajectoryChart(ep);
    const n = ep.timestamps_sec.length;
    const sc = $("ep-scrubber");
    if (n > 0) {
      sc.min = 0; sc.max = n - 1;
      const mid = Math.floor(n / 2);
      sc.value = mid; sc.disabled = false;
      loadEpisodeFrame(ep.episode_id, mid, n);
    } else { sc.disabled = true; }
  }

  // =========================================================================
  // DYNAMIC CROSSHAIR / FLICK PHASE VISUALIZER (Auto-Paused When Hidden)
  // =========================================================================
  function getVizCurve(progress) {
    const ep = state.vizEpisode;
    if (ep && Array.isArray(ep.error_x_deg) && ep.error_x_deg.length >= 2) {
      const arr = ep.error_x_deg;
      const maxAbs = Math.max(2.5, ...arr.map((v) => Math.abs(v)));
      const fIdx = progress * (arr.length - 1);
      const i0 = Math.floor(fIdx);
      const i1 = Math.min(arr.length - 1, i0 + 1);
      const frac = fIdx - i0;
      const val = arr[i0] + (arr[i1] - arr[i0]) * frac;
      return { normX: Math.max(-1, Math.min(1, -val / maxAbs)), errDeg: val, cls: ep.classification || "clean" };
    }
    // Synthetic demonstration curves when no episode is loaded
    const mode = state.vizMode || "overshoot";
    let normX = 0;
    if (mode === "overshoot") {
      // Flick from left (-0.82) -> shoots past target to +0.34 -> settles back to 0 -> exit drift
      if (progress < 0.32) {
        const u = progress / 0.32;
        normX = -0.82 + 1.16 * (1 - Math.pow(1 - u, 3));
      } else if (progress < 0.78) {
        const u = (progress - 0.32) / 0.46;
        normX = 0.34 * Math.exp(-3.8 * u) * Math.cos(u * Math.PI * 1.4);
      } else {
        const u = (progress - 0.78) / 0.22;
        normX = 0.06 * Math.sin(u * Math.PI);
      }
      return { normX, errDeg: normX * 4.2, cls: "overshoot" };
    }
    if (mode === "undershoot") {
      // Flick from left (-0.82) -> stops short at -0.28 -> micro-corrects to 0
      if (progress < 0.32) {
        const u = progress / 0.32;
        normX = -0.82 + 0.54 * (1 - Math.pow(1 - u, 3));
      } else if (progress < 0.78) {
        const u = (progress - 0.32) / 0.46;
        normX = -0.28 * (1 - u * u * (3 - 2 * u));
      } else {
        normX = -0.02;
      }
      return { normX, errDeg: normX * 4.2, cls: "undershoot" };
    }
    // Clean arrival
    if (progress < 0.32) {
      const u = progress / 0.32;
      normX = -0.82 + 0.82 * (1 - Math.pow(1 - u, 3));
    } else {
      normX = 0.02 * Math.sin((progress - 0.32) * Math.PI * 3);
    }
    return { normX, errDeg: normX * 4.2, cls: "clean" };
  }

  function updateVizBanner() {
    const banner = $("viz-rec-banner");
    if (!banner) return;
    const rep = state.advisorPayload?.report;
    const ep = state.vizEpisode;
    if (rep && ep) {
      const ph = rep.ads_phase_summary || {};
      $("viz-p-in-val").textContent = ph.ads_episodes ? `${ph.ads_in_avg_err_deg || 0}°` : ep.classification;
      $("viz-p-hold-val").textContent = `${Math.round(ep.smoothness_score || 0)}/100`;
      $("viz-p-out-val").textContent = ph.ads_episodes ? `${ph.ads_out_avg_err_deg || 0}°` : "—";
      banner.className = `callout ${ep.classification === "overshoot" ? "red" : ""}`;
      banner.textContent = `${rep.primary_label}: ${rep.primary_recommended_display} — ${rep.headline}`;
      return;
    }
    const mode = state.vizMode || "overshoot";
    $("viz-p-in-val").textContent = mode === "overshoot" ? "+1.4°" : mode === "undershoot" ? "-1.2°" : "0.1°";
    $("viz-p-hold-val").textContent = mode === "overshoot" ? "micro-fix" : mode === "undershoot" ? "drag-in" : "locked";
    $("viz-p-out-val").textContent = mode === "overshoot" ? "re-center" : "clean";
    banner.className = `callout ${mode === "overshoot" ? "red" : ""}`;
    banner.textContent = mode === "overshoot" ? t("viz_rec_demo_over") : mode === "undershoot" ? t("viz_rec_demo_under") : t("viz_rec_demo_clean");
  }

  function renderFlickFrame(now) {
    if (document.hidden || state.currentView !== "advisor") {
      state.vizRaf = null;
      return;
    }
    const canvas = $("flick-viz-canvas");
    if (!canvas) { state.vizRaf = null; return; }
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = canvas.getBoundingClientRect();
    if (rect.width > 10 && rect.height > 10) {
      const targetW = Math.round(rect.width * dpr);
      const targetH = Math.round(rect.height * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
    }
    const ctx = canvas.getContext("2d");
    const W = canvas.width;
    const H = canvas.height;
    if (!W || !H) {
      state.vizRaf = requestAnimationFrame(renderFlickFrame);
      return;
    }

    if (!state.vizStartTs) state.vizStartTs = now;
    const cycleMs = 2800;
    const progress = ((now - state.vizStartTs) % cycleMs) / cycleMs;

    // Highlight active ADS phase pill
    const pIn = $("viz-p-in"), pHold = $("viz-p-hold"), pOut = $("viz-p-out");
    if (pIn && pHold && pOut) {
      pIn.classList.toggle("active", progress < 0.32);
      pHold.classList.toggle("active", progress >= 0.32 && progress < 0.78);
      pOut.classList.toggle("active", progress >= 0.78);
    }

    ctx.clearRect(0, 0, W, H);
    const cx = W * 0.56;
    const cy = H * 0.52;
    const span = W * 0.38;

    // Subtle Undershoot (left of target) & Overshoot (right of target) zones
    ctx.fillStyle = "rgba(154, 161, 174, 0.06)";
    ctx.fillRect(cx - span, 10 * dpr, span - 14 * dpr, H - 20 * dpr);
    ctx.fillStyle = "rgba(224, 62, 54, 0.08)";
    ctx.fillRect(cx + 14 * dpr, 10 * dpr, W - (cx + 14 * dpr) - 12 * dpr, H - 20 * dpr);

    // Axis line & target center line
    ctx.strokeStyle = "rgba(255,255,255,0.09)";
    ctx.lineWidth = 1 * dpr;
    ctx.beginPath();
    ctx.moveTo(20 * dpr, cy);
    ctx.lineTo(W - 20 * dpr, cy);
    ctx.stroke();

    ctx.strokeStyle = "rgba(236,238,242,0.35)";
    ctx.setLineDash([4 * dpr, 4 * dpr]);
    ctx.beginPath();
    ctx.moveTo(cx, 14 * dpr);
    ctx.lineTo(cx, H - 14 * dpr);
    ctx.stroke();
    ctx.setLineDash([]);

    // Zone labels
    ctx.font = `${10.5 * dpr}px "IBM Plex Mono", monospace`;
    ctx.fillStyle = "rgba(154, 161, 174, 0.75)";
    ctx.textAlign = "left";
    ctx.fillText(t("viz_under_lbl"), 24 * dpr, 24 * dpr);
    ctx.fillStyle = "rgba(224, 62, 54, 0.88)";
    ctx.textAlign = "right";
    ctx.fillText(t("viz_over_lbl"), W - 24 * dpr, 24 * dpr);
    ctx.fillStyle = "rgba(236, 238, 242, 0.75)";
    ctx.textAlign = "center";
    ctx.fillText(t("viz_target"), cx, 24 * dpr);

    // Target circle
    ctx.strokeStyle = "rgba(236, 238, 242, 0.55)";
    ctx.lineWidth = 1.6 * dpr;
    ctx.beginPath();
    ctx.arc(cx, cy, 13 * dpr, 0, Math.PI * 2);
    ctx.stroke();

    // Draw trajectory trail
    const steps = 40;
    ctx.beginPath();
    for (let i = 0; i <= steps; i++) {
      const p = (i / steps) * progress;
      const pt = getVizCurve(p);
      const px = cx + pt.normX * span;
      const py = cy + Math.sin(p * Math.PI * 2) * 5 * dpr;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    const cur = getVizCurve(progress);
    const isOver = cur.normX > 0.08;
    ctx.strokeStyle = isOver ? "#E03E36" : "#ECEEF2";
    ctx.lineWidth = 2.2 * dpr;
    ctx.stroke();

    // Animated crosshair dot
    const dotX = cx + cur.normX * span;
    const dotY = cy + Math.sin(progress * Math.PI * 2) * 5 * dpr;
    ctx.fillStyle = isOver ? "rgba(224, 62, 54, 0.28)" : "rgba(236, 238, 242, 0.22)";
    ctx.beginPath();
    ctx.arc(dotX, dotY, 11 * dpr, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = isOver ? "#E03E36" : "#ECEEF2";
    ctx.beginPath();
    ctx.arc(dotX, dotY, 4.5 * dpr, 0, Math.PI * 2);
    ctx.fill();

    // Live error readout
    ctx.font = `${11 * dpr}px "IBM Plex Mono", monospace`;
    ctx.fillStyle = isOver ? "#f38b86" : "#ECEEF2";
    ctx.textAlign = "right";
    ctx.fillText(`${cur.errDeg >= 0 ? "+" : ""}${cur.errDeg.toFixed(1)}°`, W - 24 * dpr, H - 14 * dpr);

    state.vizRaf = requestAnimationFrame(renderFlickFrame);
  }

  function startFlickViz() {
    if (state.vizRaf || document.hidden || state.currentView !== "advisor") return;
    state.vizStartTs = 0;
    state.vizRaf = requestAnimationFrame(renderFlickFrame);
  }

  function stopFlickViz() {
    if (state.vizRaf) {
      cancelAnimationFrame(state.vizRaf);
      state.vizRaf = null;
    }
  }

  // =========================================================================
  // MATCH LOG & 1-CLICK QUICK SCAN
  // =========================================================================
  function renderMatchLog(entries) {
    state.matchLog = Array.isArray(entries) ? entries : [];
    const cnt = $("mlog-count-lbl");
    if (cnt) cnt.textContent = `${state.matchLog.length} ${state.lang === "en" ? "logged" : "зап."}`;
    const host = $("match-log-list");
    if (!host) return;
    host.innerHTML = "";
    if (!state.matchLog.length) {
      host.innerHTML = `<div class="sub-meta" style="padding:8px 0;">${escapeHtml(t("mlog_empty"))}</div>`;
      return;
    }
    state.matchLog.forEach((m) => {
      const div = document.createElement("div");
      div.className = "mlog-item";
      const tagHtml = (m.tags || []).map((tg) => `<span class="mlog-tag ${tg === "overshoot" ? "red" : ""}">${escapeHtml(tg)}</span>`).join("");
      const clipBadge = m.video_name ? `<span class="mlog-tag">${escapeHtml(m.video_name)}</span>` : "";
      const scanBadge = m.last_scan_summary ? `<span class="mlog-tag red">${escapeHtml(m.last_scan_summary)}</span>` : "";
      div.innerHTML = `
        <div class="mlog-item-main">
          <div class="mlog-item-head">
            <span class="mlog-item-title">${escapeHtml(m.title)}</span>
            <span class="sub-meta mono" style="font-size:11px;">${escapeHtml(m.played_at || "")}</span>
            ${m.mode_weapon ? `<span class="sub-meta" style="font-size:12px;">· ${escapeHtml(m.mode_weapon)}</span>` : ""}
          </div>
          <div class="sub-meta mono" style="font-size:11.5px;">${escapeHtml(m.preset_summary || "")}</div>
          ${m.notes ? `<div class="sub-meta" style="font-size:12px; color:var(--text);">${escapeHtml(m.notes)}</div>` : ""}
          <div style="display:flex; gap:5px; flex-wrap:wrap; margin-top:2px;">${tagHtml}${clipBadge}${scanBadge}</div>
        </div>
        <div style="display:flex; gap:6px; flex-shrink:0;">
          ${m.has_video
            ? `<button type="button" class="btn primary sm" data-qscan="${m.id}" style="height:28px; padding:0 10px; font-size:11.5px;">${t("btn_quick_scan")}</button>`
            : `<button type="button" class="btn sm" data-attach="${m.id}" style="height:28px; padding:0 9px; font-size:11.5px;">${t("btn_attach_clip")}</button>`}
          <button type="button" class="btn sm" data-mdel="${m.id}" style="height:28px; width:28px; padding:0; font-size:13px;">×</button>
        </div>
      `;
      const qBtn = div.querySelector("[data-qscan]");
      if (qBtn) {
        qBtn.onclick = async () => {
          const r = await api().quick_scan_match(m.id);
          if (r && r.ok) {
            if (r.vod) renderVodMeta(r.vod);
            $("btn-start-cv").disabled = true;
            $("btn-choose-vod").disabled = true;
            $("btn-cancel-cv").disabled = false;
            $("cv-progress-fill").style.width = "3%";
            switchView("vod");
            showToast(t("toast_qscan_start"));
          } else if (r && r.message) {
            showToast(r.message);
          }
        };
      }
      const aBtn = div.querySelector("[data-attach]");
      if (aBtn) {
        aBtn.onclick = async () => {
          const r = await api().attach_match_video(m.id);
          if (r && r.ok) renderMatchLog(r.entries);
        };
      }
      div.querySelector("[data-mdel]").onclick = async () => {
        const r = await api().delete_match_log_entry(m.id);
        if (r && r.ok) renderMatchLog(r.entries);
      };
      host.appendChild(div);
    });
  }

  async function loadEpisodeFrame(epId, idx, total) {
    const res = await api().get_episode_frame(epId, idx);
    const box = $("ep-frame-box");
    if (res.ok && res.image_url) {
      box.innerHTML = `<img src="${res.image_url}" alt="Frame"/>`;
      $("ep-scrub-lbl").textContent = `${t("lbl_frame")} ${idx + 1}/${total} · ${res.timestamp_sec.toFixed(2)}${t("unit_sec")} · ${res.error_x_deg >= 0 ? "+" : ""}${res.error_x_deg.toFixed(2)}°`;
    } else {
      box.textContent = res.message || (state.lang === "en" ? "Source video file not found on disk" : "Исходный видеофайл не найден на диске");
      $("ep-scrub-lbl").textContent = `${t("lbl_frame")} ${idx + 1}/${total}`;
    }
  }

  // =========================================================================
  // MAINTENANCE MODAL
  // =========================================================================
  async function openMaintModal() {
    renderMaintInfo(await api().get_maintenance_info());
    $("maint-modal").classList.add("open");
  }

  function renderMaintInfo(info) {
    const en = state.lang === "en";
    $("maint-ver-line").textContent = `v${info.version.version} · ${info.app_dir}`;
    $("maint-repo").value = info.version.github_repo || "";
    const st = info.stats;
    $("btn-rollback").disabled = !st.backup_exists;
    $("maint-stats-box").innerHTML = en
      ? `Reports (data/reports): <b>${st.reports_count} files · ${st.reports_mb.toFixed(2)} MB</b><br/>` +
        `Backup (_backup/app_prev): <b>${st.backup_exists ? "present" : "none"} · ${st.backup_mb.toFixed(2)} MB</b><br/>` +
        `Cache & temp files: <b>${(st.tmp_mb + st.pycache_mb).toFixed(2)} MB</b>`
      : `Отчёты (data/reports): <b>${st.reports_count} шт. · ${st.reports_mb.toFixed(2)} МБ</b><br/>` +
        `Бэкап (_backup/app_prev): <b>${st.backup_exists ? "есть" : "нет"} · ${st.backup_mb.toFixed(2)} МБ</b><br/>` +
        `Кэш и временные файлы: <b>${(st.tmp_mb + st.pycache_mb).toFixed(2)} МБ</b>`;
  }

  // =========================================================================
  // BOOTSTRAP
  // =========================================================================
  async function init() {
    const initData = await api().get_initial_state();
    state.games = initData.games;
    state.lang = initData.language === "ru" ? "ru" : "en";
    $("ver-chip").textContent = `v${initData.version.version}`;
    updateBackendBadge(initData.backend);

    const gameOpts = state.games.map((g) => ({ value: g.id, label: g.name }));
    createSelect("cs-game-select", gameOpts, initData.game_state.active_game_id, async (val) => renderGameState(await api().select_game(val)));
    createSelect("cs-conv-dst", gameOpts, "cs2", recalcConverter);
    createSelect("cs-conv-method", [
      { value: "360_distance", label: t("conv_m_360") },
      { value: "mdv_0", label: t("conv_m_mdv0") },
      { value: "mdv_100", label: t("conv_m_mdv100") },
      { value: "mdv_custom", label: t("conv_m_custom") },
    ], "360_distance", recalcConverter);

    const hs = initData.hardware_state;
    createSelect("cs-cal-axis", [
      { value: "X", label: t("axis_x") },
      { value: "Y", label: t("axis_y") },
      { value: "XY", label: t("axis_xy") },
    ], "X", null);
    createSelect("cs-hw-polling", ["125", "500", "1000", "2000", "4000", "8000"].map((v) => ({ value: v, label: `${v} Hz` })), String(hs.profile.mouse.polling_hz), () => pushHardware());
    createSelect("cs-hw-accel", ["Off", "Linear", "Classic", "Motivity"].map((v) => ({ value: v, label: v })), hs.profile.mouse.external_accel, () => pushHardware());
    createSelect("cs-adv-scope", [{ value: "ALL", label: t("scope_all") }], "ALL", renderEpisodeTable);

    applyLanguage(state.lang);
    renderHzBar(0);
    renderHardwareState(hs);
    renderGameState(initData.game_state);
    renderMatchLog(initData.match_log || []);
    updateVizBanner();

    // Language switcher (EN | RU)
    document.querySelectorAll("#seg-lang .chip-btn").forEach((btn) => {
      btn.onclick = async () => {
        const nextLang = btn.getAttribute("data-lang");
        if (!nextLang || nextLang === state.lang) return;
        const r = await api().set_language(nextLang);
        if (r && r.language) {
          applyLanguage(r.language);
          renderHardwareState(r.hardware_state);
          renderGameState(r.game_state);
          renderMatchLog(state.matchLog);
          updateVizBanner();
          if (r.advisor) renderAdvisor(r.advisor, false);
        }
      };
    });

    // Quick Setup vs Pro Mode toggles
    document.querySelectorAll("#seg-calc-mode .chip-btn").forEach((btn) => {
      btn.onclick = () => setCalcMode(btn.getAttribute("data-cmode"));
    });
    document.querySelectorAll("#seg-qs-feel .chip-btn").forEach((btn) => {
      btn.onclick = () => {
        state.qsFeel = btn.getAttribute("data-feel") || "over";
        document.querySelectorAll("#seg-qs-feel .chip-btn").forEach((b) => b.classList.toggle("active", b === btn));
        updateQuickSetup();
      };
    });
    if ($("qs-dpi")) {
      $("qs-dpi").addEventListener("change", () => {
        $("in-dpi").value = $("qs-dpi").value;
        pushGameProfile({ use_true_dpi: false, dpi: parseFloat($("qs-dpi").value) || 1600 });
      });
    }
    if ($("qs-sens")) {
      $("qs-sens").addEventListener("change", () => {
        $("in-sens").value = $("qs-sens").value;
        pushGameProfile({ sensitivity: parseFloat($("qs-sens").value) || 2.9 });
      });
    }
    if ($("btn-qs-copy")) {
      $("btn-qs-copy").onclick = () => {
        if ($("qs-result-vals")) copyText($("qs-result-vals").textContent);
      };
    }
    if ($("btn-qs-apply")) {
      $("btn-qs-apply").onclick = async () => {
        if (!state.qsRecSens) return;
        $("in-sens").value = state.qsRecSens;
        await pushGameProfile({ sensitivity: state.qsRecSens });
        showToast(t("toast_rec_applied"));
      };
    }
    // On Web (GitHub Pages), land directly on Quick Setup Calculator so visitors get instant value in 5 seconds!
    if (window.__IS_WEB_MODE) {
      setCalcMode("quick");
      switchView("calc");
    }

    // Ergonomics & Inertia/Glide 1-click selectors
    $("btn-goto-cal").onclick = () => switchView("dpi");
    document.querySelectorAll("#seg-weight-class .chip-btn").forEach((btn) => {
      btn.onclick = () => pushHardware({ mouse_weight_class: btn.getAttribute("data-val") });
    });
    document.querySelectorAll("#seg-pad-surface .chip-btn").forEach((btn) => {
      btn.onclick = () => pushHardware({ pad_surface_type: btn.getAttribute("data-val") });
    });
    document.querySelectorAll("#grip-selector .visual-choice").forEach((btn) => {
      btn.onclick = () => pushHardware({ grip_type: btn.getAttribute("data-grip") });
    });
    document.querySelectorAll("#layout-selector .visual-choice").forEach((btn) => {
      btn.onclick = () => pushHardware({ finger_layout: btn.getAttribute("data-layout") });
    });
    document.querySelectorAll("#space-chips .chip-btn").forEach((btn) => {
      btn.onclick = () => {
        $("hw-space-cm").value = btn.getAttribute("data-space");
        pushHardware({ space_cm: parseFloat(btn.getAttribute("data-space")) });
      };
    });
    $("hw-space-cm").addEventListener("change", () => pushHardware());

    // MW4 Mode segmented chips
    document.querySelectorAll("#seg-ads-fov .chip-btn").forEach((btn) => {
      btn.onclick = () => pushGameProfile({ ads_fov_mode: btn.getAttribute("data-val") });
    });
    document.querySelectorAll("#seg-ads-type .chip-btn").forEach((btn) => {
      btn.onclick = () => pushGameProfile({ ads_sens_type: btn.getAttribute("data-val") });
    });
    document.querySelectorAll("#seg-ads-timing .chip-btn").forEach((btn) => {
      btn.onclick = () => pushGameProfile({ ads_transition_timing: btn.getAttribute("data-val") });
    });
    document.querySelectorAll("#seg-optic-pos .chip-btn").forEach((btn) => {
      btn.onclick = () => pushGameProfile({ optic_position: btn.getAttribute("data-val") });
    });

    // Flick Visualizer demo scenario toggles
    document.querySelectorAll("#seg-viz-mode .chip-btn").forEach((btn) => {
      btn.onclick = () => {
        state.vizMode = btn.getAttribute("data-viz") || "overshoot";
        state.vizEpisode = null;
        state.vizStartTs = 0;
        document.querySelectorAll("#seg-viz-mode .chip-btn").forEach((b) => b.classList.toggle("active", b === btn));
        updateVizBanner();
      };
    });

    // Match Log quick-add & tag chips
    document.querySelectorAll("#mlog-tag-chips .chip-btn").forEach((btn) => {
      btn.onclick = () => btn.classList.toggle("active");
    });
    $("btn-mlog-clip").onclick = async () => {
      const r = await api().pick_match_video_path();
      if (r && r.ok) {
        state.pendingMatchClip = r.path;
        $("mlog-pending-clip").textContent = r.name;
      }
    };
    $("btn-mlog-add").onclick = async () => {
      const tags = Array.from(document.querySelectorAll("#mlog-tag-chips .chip-btn.active")).map((b) => b.getAttribute("data-mtag"));
      const r = await api().add_match_log_entry({
        title: $("in-mlog-title").value.trim(),
        mode_weapon: $("in-mlog-weapon").value.trim(),
        notes: $("in-mlog-notes").value.trim(),
        tags,
        video_path: state.pendingMatchClip,
      });
      if (r && r.ok) {
        $("in-mlog-title").value = "";
        $("in-mlog-weapon").value = "";
        $("in-mlog-notes").value = "";
        state.pendingMatchClip = null;
        $("mlog-pending-clip").textContent = "";
        document.querySelectorAll("#mlog-tag-chips .chip-btn.active").forEach((b) => b.classList.remove("active"));
        renderMatchLog(r.entries);
        showToast(t("toast_mlog_saved"));
      }
    };
    document.querySelectorAll("#mdc-chips .chip-btn").forEach((btn) => {
      btn.onclick = () => {
        const val = parseFloat(btn.getAttribute("data-mdc"));
        $("in-mdv").value = val.toFixed(2);
        pushGameProfile({ mdv_coeff: val });
      };
    });

    ["chk-use-true-dpi", "in-dpi", "in-sens", "in-fov", "in-mdv"].forEach((id) => $(id).addEventListener("change", () => pushGameProfile()));
    $("sl-fov").oninput = () => { $("in-fov").value = $("sl-fov").value; };
    $("sl-fov").onchange = () => pushGameProfile();

    $("btn-apply-mdc").onclick = async () => {
      renderGameState(await api().apply_mdc_multipliers());
      showToast(t("toast_mdc_applied"));
    };
    $("btn-copy-all-slots").onclick = () => {
      if (!state.gameState) return;
      const lines = state.gameState.zoom_table.map((z) => `${z.label}: ${Number(z.multiplier).toFixed(2)} (${z.cm_per_360.toFixed(1)} ${t("unit_cm360")})`);
      copyText(lines.join("\n"));
    };
    $("btn-add-tier").onclick = async () => {
      const tiers = collectZoomTiers();
      tiers.push({ label: "Custom Zoom", zoom_factor: 2.0, multiplier: 1.0 });
      renderGameState(await api().update_zoom_tiers(tiers));
    };
    $("btn-reset-tiers").onclick = async () => renderGameState(await api().reset_zoom_tiers());
    $("btn-import-cfg").onclick = async () => {
      const r = await api().import_text_config();
      if (r.ok) { renderGameState(r.game_state); showToast(r.message); }
      else if (!r.cancelled) showToast(r.message || (state.lang === "en" ? "Config not recognized" : "Конфиг не распознан"));
    };
    $("btn-save-snap").onclick = async () => {
      const name = $("in-snap-name").value.trim();
      const r = await api().save_preset_snapshot(name, "");
      if (r.ok) {
        $("in-snap-name").value = "";
        renderGameState(r.game_state);
        showToast(`${t("toast_snap_saved")}: ${r.snapshot.name}`);
      }
    };
    $("btn-copy-conv").onclick = () => { if (state.lastConvSens) copyText(state.lastConvSens); };

    // Sensor & DPI inputs
    ["hw-dpix", "hw-tdpix", "hw-msync", "hw-asnap", "hw-ripple"].forEach((id) => $(id).addEventListener("change", () => pushHardware()));

    document.querySelectorAll("#cal-dist-chips .chip-btn").forEach((btn) => {
      btn.onclick = () => {
        $("cal-dist").value = btn.getAttribute("data-dist");
        document.querySelectorAll("#cal-dist-chips .chip-btn").forEach((b) => b.classList.toggle("active", b === btn));
      };
    });
    $("dpi-ring-btn").onclick = () => (state.calMeasuring ? stopDpiCal() : startDpiCal());
    $("btn-reset-dpi").onclick = async () => renderCalSnapshot(await api().reset_dpi_calibration());
    $("btn-apply-dpi").onclick = async () => {
      if (!state.lastTrueDpi) return;
      const r = await api().apply_true_dpi(state.selects["cs-cal-axis"].getValue(), state.lastTrueDpi);
      renderHardwareState(r.hardware_state); renderGameState(r.game_state);
      showToast(`${t("toast_dpi_applied")}: ${state.lastTrueDpi.toFixed(1)}`);
    };

    // VOD & ONNX
    $("btn-choose-onnx").onclick = async () => {
      const r = await api().choose_custom_onnx();
      if (r.ok) { renderGameState(r.game_state); showToast(state.lang === "en" ? "ONNX model updated" : "ONNX-модель обновлена"); }
    };
    $("btn-choose-vod").onclick = async () => {
      $("cv-status-txt").textContent = state.lang === "en" ? "Reading metadata..." : "Чтение метаданных...";
      const r = await api().choose_vod_file();
      if (r.ok) renderVodMeta(r);
      else if (!r.cancelled) showToast(r.message || (state.lang === "en" ? "Failed to open video" : "Ошибка открытия видео"));
    };
    $("btn-start-cv").onclick = async () => {
      const r = await api().start_vod_analysis();
      if (r.ok) {
        $("btn-start-cv").disabled = true; $("btn-choose-vod").disabled = true; $("btn-cancel-cv").disabled = false;
        $("cv-progress-fill").style.width = "2%";
        $("cv-status-txt").textContent = state.lang === "en" ? "Starting CV pipeline..." : "Запуск CV-пайплайна...";
      } else showToast(r.message);
    };
    $("btn-cancel-cv").onclick = async () => {
      await api().cancel_vod_analysis();
      $("btn-cancel-cv").disabled = true;
      $("cv-status-txt").textContent = state.lang === "en" ? "Stopping analysis..." : "Остановка анализа...";
    };

    // Advisor
    async function loadReportsAction() {
      const r = await api().load_report_files();
      if (r.ok && r.advisor) { renderAdvisor(r.advisor, true); showToast(state.lang === "en" ? "Report loaded" : "Отчёт загружен"); }
      else if (!r.cancelled) showToast(r.message || (state.lang === "en" ? "Load error" : "Ошибка загрузки"));
    }
    $("btn-load-reports").onclick = loadReportsAction;
    $("btn-empty-load").onclick = loadReportsAction;
    $("btn-empty-vod").onclick = () => switchView("vod");
    $("ep-scrubber").oninput = () => {
      if (!state.selectedEpisodeId || !state.advisorPayload) return;
      const ep = state.advisorPayload.all_episodes.find((e) => e.episode_id === state.selectedEpisodeId);
      if (ep) loadEpisodeFrame(ep.episode_id, parseInt($("ep-scrubber").value, 10), ep.timestamps_sec.length);
    };
    $("btn-apply-rec").onclick = async () => {
      const r = await api().apply_recommendations();
      if (r.ok) {
        renderGameState(r.game_state);
        if (r.advisor) renderAdvisor(r.advisor, false);
        showToast(t("toast_rec_applied"));
      }
    };
    $("btn-export-md").onclick = async () => { const r = await api().export_advisor_report("md"); if (r.ok) showToast(`${state.lang === "en" ? "Exported" : "Экспорт"}: ${r.path}`); };
    $("btn-export-json").onclick = async () => { const r = await api().export_advisor_report("json"); if (r.ok) showToast(`${state.lang === "en" ? "Exported" : "Экспорт"}: ${r.path}`); };

    // Maintenance Modal
    $("btn-open-maint").onclick = openMaintModal;
    $("btn-close-maint").onclick = () => $("maint-modal").classList.remove("open");
    $("btn-close-maint-2").onclick = () => $("maint-modal").classList.remove("open");
    $("btn-check-online").onclick = async () => {
      const r = await api().check_updates_online($("maint-repo").value);
      if (!r.ok) return showToast(r.message);
      if (!r.release.is_newer) return showToast(state.lang === "en" ? `Up to date (v${r.current_version})` : `Актуальная версия v${r.current_version}`);
      if (r.release.download_url && confirm(state.lang === "en" ? `v${r.release.latest_version} available. Download and install?` : `Доступна v${r.release.latest_version}. Скачать и установить?`)) {
        const up = await api().download_and_apply_update(r.release.download_url);
        showToast(up.message);
        if (up.ok && confirm(state.lang === "en" ? "Restart application?" : "Перезапустить приложение?")) api().restart_app();
      }
    };
    $("btn-install-zip").onclick = async () => {
      const r = await api().install_local_patch();
      if (r.ok) { renderMaintInfo(r.maintenance); showToast(r.message); if (confirm(`${r.message}\n\n${state.lang === "en" ? "Restart?" : "Перезапустить?"}`)) api().restart_app(); }
      else if (!r.cancelled) showToast(r.message);
    };
    $("btn-rollback").onclick = async () => {
      if (!confirm(state.lang === "en" ? "Rollback to previous version from _backup/app_prev?" : "Откатить код к предыдущей версии из _backup/app_prev?")) return;
      const r = await api().rollback_version();
      if (r.ok) { renderMaintInfo(r.maintenance); showToast(r.message); if (confirm(state.lang === "en" ? "Restart?" : "Перезапустить?")) api().restart_app(); }
      else showToast(r.message);
    };
    $("btn-run-cleanup").onclick = async () => {
      const r = await api().run_cleanup($("m-chk-reports").checked, $("m-chk-backup").checked, $("m-chk-cache").checked);
      renderMaintInfo(r.maintenance);
      showToast(state.lang === "en" ? `Freed ${r.freed_mb.toFixed(2)} MB` : `Очищено ${r.freed_mb.toFixed(2)} МБ`);
    };
  }

  let booted = false;
  function bootstrap() {
    if (booted) return;
    booted = true;
    init().catch((e) => console.error("App init error:", e));
  }

  document.querySelectorAll(".rail-btn[data-view]").forEach((btn) => {
    btn.onclick = () => switchView(btn.getAttribute("data-view"));
  });

  if (window.pywebview && window.pywebview.api) {
    bootstrap();
  } else {
    window.addEventListener("pywebviewready", bootstrap);
  }
})();
