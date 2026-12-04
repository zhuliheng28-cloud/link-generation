(() => {
  "use strict";

  const CLIENT_STORAGE_KEY = "ak_hub_client_name";

  const state = {
    tasks: [],
    parsedUploadItems: [],
    latestQuoteCalc: null,
    calcTimer: null,
    eventSource: null,
    filterQuery: "",
    statusFilter: "ALL",
    ownerFilter: "ALL",
    maxWeightG: 2000,
    primaryLanUrl: window.location.origin,
    toastSeq: 0,
    pendingToasts: [],
  };

  const els = {
    ssePill: document.getElementById("sse-pill"),
    sseStatusText: document.getElementById("sse-status-text"),
    deviceNameInput: document.getElementById("device-name-input"),
    toolsPopover: document.getElementById("tools-popover"),
    btnCopyLanUrl: document.getElementById("btn-copy-lan-url"),
    configBanner: document.getElementById("config-warning-banner"),
    configBannerText: document.getElementById("config-warning-text"),
    macEndpointInfo: document.getElementById("mac-endpoint-info"),
    footerLanUrl: document.getElementById("footer-lan-url"),
    tabManual: document.getElementById("tab-manual"),
    tabUpload: document.getElementById("tab-upload"),
    panelManual: document.getElementById("panel-manual"),
    panelUpload: document.getElementById("panel-upload"),
    manualForm: document.getElementById("manual-form"),
    clientName: document.getElementById("client-name"),
    sourceUrls: document.getElementById("source-urls"),
    autoCalcSection: document.getElementById("auto-calc-section"),
    autoCalcGrid: document.getElementById("auto-calc-grid"),
    directQuoteSection: document.getElementById("direct-quote-section"),
    expressFeeField: document.getElementById("express-fee-field"),
    costCnyField: document.getElementById("cost-cny-field"),
    weightField: document.getElementById("weight-field"),
    channelsDisclosure: document.getElementById("channels-disclosure"),
    costCny: document.getElementById("cost-cny"),
    weightVal: document.getElementById("weight-val"),
    weightUnit: document.getElementById("weight-unit"),
    weightHint: document.getElementById("weight-hint"),
    marginPct: document.getElementById("margin-pct"),
    exchangeRate: document.getElementById("exchange-rate"),
    countrySelect: document.getElementById("country-select"),
    channelPref: document.getElementById("channel-pref"),
    directPrice: document.getElementById("direct-price"),
    directWeightG: document.getElementById("direct-weight-g"),
    shippingTemplate: document.getElementById("shipping-template"),
    akCategory: document.getElementById("ak-category"),
    taskNote: document.getElementById("task-note"),
    advancedOptions: document.getElementById("advanced-options"),
    advancedSummaryBadge: document.getElementById("advanced-summary-badge"),
    previewQuoteUsd: document.getElementById("preview-quote-usd"),
    previewChannel: document.getElementById("preview-channel"),
    previewProfit: document.getElementById("preview-profit"),
    previewChannelsBody: document.getElementById("preview-channels-body"),
    btnDownloadPreviewXlsx: document.getElementById("btn-download-preview-xlsx"),
    manualFeedback: document.getElementById("manual-form-feedback"),
    btnSubmitManual: document.getElementById("btn-submit-manual"),
    uploadForm: document.getElementById("upload-form"),
    fileDropzone: document.getElementById("file-dropzone"),
    uploadFileInput: document.getElementById("upload-file-input"),
    dropzoneLabel: document.getElementById("dropzone-label"),
    uploadFallbackUrl: document.getElementById("upload-fallback-url"),
    uploadShippingTemplate: document.getElementById("upload-shipping-template"),
    uploadCategory: document.getElementById("upload-category"),
    uploadChannelPref: document.getElementById("upload-channel-pref"),
    uploadClientName: document.getElementById("upload-client-name"),
    uploadSummaryBadge: document.getElementById("upload-summary-badge"),
    btnParseFile: document.getElementById("btn-parse-file"),
    btnSubmitBatch: document.getElementById("btn-submit-batch"),
    uploadPreviewArea: document.getElementById("upload-preview-area"),
    parsedCount: document.getElementById("parsed-count"),
    uploadPreviewBody: document.getElementById("upload-preview-body"),
    uploadFeedback: document.getElementById("upload-feedback"),
    queueStatsSummary: document.getElementById("queue-stats-summary"),
    btnArchiveCompleted: document.getElementById("btn-archive-completed"),
    filterChipArchived: document.getElementById("filter-chip-archived"),
    ownerFilter: document.getElementById("owner-filter"),
    filterForm: document.getElementById("filter-form"),
    searchInput: document.getElementById("search-input"),
    statusFilterBtns: Array.from(document.querySelectorAll(".filter-chip")),
    tasksTbody: document.getElementById("tasks-tbody"),
    shippingDatalist: document.getElementById("shipping-tpl-list"),
    categoryDatalist: document.getElementById("ak-category-list"),
    detailDialog: document.getElementById("detail-dialog"),
    detailTitle: document.getElementById("detail-title"),
    detailBody: document.getElementById("detail-body"),
    confirmDialog: document.getElementById("confirm-variants-dialog"),
    confirmTitle: document.getElementById("confirm-variants-title"),
    confirmHero: document.getElementById("confirm-variants-hero"),
    confirmGroupWrap: document.getElementById("confirm-group-wrap"),
    confirmGroupToggle: document.getElementById("confirm-group-toggle"),
    confirmGroupLabel: document.getElementById("confirm-group-label"),
    confirmSummary: document.getElementById("confirm-variants-summary"),
    confirmTbody: document.getElementById("confirm-variants-tbody"),
    confirmFeedback: document.getElementById("confirm-variants-feedback"),
    btnConfirmCancel: document.getElementById("btn-confirm-variants-cancel"),
    btnConfirmSubmit: document.getElementById("btn-confirm-variants-submit"),
    toastRegion: document.getElementById("toast-region"),
    announcer: document.getElementById("aria-announcer"),
  };

  function safeHttpUrl(raw) {
    if (!raw || typeof raw !== "string") return null;
    try {
      const parsed = new URL(raw.trim());
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
      return null;
    } catch {
      return null;
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showAlert(container, tone, text) {
    container.dataset.tone = tone;
    container.textContent = text;
    container.hidden = false;
  }

  function clearAlert(container) {
    container.hidden = true;
    container.textContent = "";
  }

  function hideToolsPopover() {
    if (!els.toolsPopover) return;
    if (typeof els.toolsPopover.hidePopover === "function") {
      try { els.toolsPopover.hidePopover(); } catch {}
    } else {
      els.toolsPopover.classList.remove(":popover-open");
    }
  }

  function updateSummaryBadges() {
    if (els.advancedSummaryBadge) {
      const pref = (els.channelPref?.value || "Aliexpress 普货").replace(/^线路:/, "");
      const tpl = els.shippingTemplate.value.trim() || "普货 包邮";
      const m = els.marginPct.value.trim() || "20";
      els.advancedSummaryBadge.textContent = `${pref} · ${tpl} · ${m}%`;
    }
    if (els.uploadSummaryBadge) {
      const uTpl = els.uploadShippingTemplate.value.trim() || "普货 包邮";
      const uCat = els.uploadCategory.value.trim() || "自动判断";
      const shortUCat = uCat === "自动判断" ? "自动分类" : uCat.split("(")[0];
      els.uploadSummaryBadge.textContent = `${uTpl} · ${shortUCat}`;
    }
  }

  function getCurrentDeviceName() {
    return (
      (els.deviceNameInput?.value || "").trim() ||
      (els.clientName?.value || "").trim() ||
      "Win-Workstation"
    );
  }

  function restoreSavedClientName() {
    try {
      const saved = window.localStorage.getItem(CLIENT_STORAGE_KEY);
      if (saved && saved.trim()) {
        const clean = saved.trim();
        if (els.deviceNameInput) els.deviceNameInput.value = clean;
        if (els.clientName) els.clientName.value = clean;
        if (els.uploadClientName) els.uploadClientName.value = clean;
      }
    } catch {}
  }

  function persistClientName(name, shouldRender = false) {
    const clean = (name || "").trim();
    if (!clean) return;
    try {
      window.localStorage.setItem(CLIENT_STORAGE_KEY, clean);
    } catch {}
    if (els.deviceNameInput && els.deviceNameInput.value !== clean) els.deviceNameInput.value = clean;
    if (els.clientName && els.clientName.value !== clean) els.clientName.value = clean;
    if (els.uploadClientName && els.uploadClientName.value !== clean) els.uploadClientName.value = clean;
    if (shouldRender) renderTasks();
  }

  function applyNumericCustomValidity(field) {
    if (!field || field.disabled) return;
    if (field === els.weightVal) {
      const val = parseFloat(field.value);
      const grams = els.weightUnit.value === "kg" ? val * 1000 : val;
      if (field.value.trim() && (!Number.isFinite(val) || val <= 0 || grams > state.maxWeightG)) {
        field.setCustomValidity(`重量必须大于 0 且不超过 ${state.maxWeightG}g`);
        return;
      }
    } else if (field === els.marginPct) {
      const m = parseFloat(field.value);
      if (field.value.trim() && (!Number.isFinite(m) || m < 0 || m >= 100)) {
        field.setCustomValidity("利润率必须在 0% ~ 99.99% 之间");
        return;
      }
    } else if (field === els.exchangeRate) {
      const r = parseFloat(field.value);
      if (field.value.trim() && (!Number.isFinite(r) || r <= 0)) {
        field.setCustomValidity("汇率必须大于 0");
        return;
      }
    } else if (field === els.directPrice) {
      const p = parseFloat(field.value);
      if (field.value.trim() && (!Number.isFinite(p) || p <= 0)) {
        field.setCustomValidity("报价必须大于 0");
        return;
      }
    }
    if (field.setCustomValidity) field.setCustomValidity("");
  }

  function setupValidationSync() {
    const linkError = (input, shown) => {
      const errId = input.dataset.error;
      if (!errId) return;
      const ids = (input.getAttribute("aria-describedby") || "")
        .split(/\s+/)
        .filter((id) => id && id !== errId);
      if (shown) ids.push(errId);
      if (ids.length) input.setAttribute("aria-describedby", ids.join(" "));
      else input.removeAttribute("aria-describedby");
    };

    const supportsUserInvalid = typeof CSS !== "undefined" && CSS.supports("selector(:user-invalid)");
    const dirty = new WeakMap();

    const syncField = (field, fromSubmitOrBlur) => {
      if (!field.matches || !field.matches("input, select, textarea")) return;
      if (fromSubmitOrBlur === "blur" || fromSubmitOrBlur === "invalid") {
        applyNumericCustomValidity(field);
      }
      if (supportsUserInvalid) {
        const invalid = field.matches(":user-invalid");
        field.setAttribute("aria-invalid", invalid ? "true" : "false");
        linkError(field, invalid);
      } else {
        const stateObj = dirty.get(field) || { touched: false, blurred: false };
        if (fromSubmitOrBlur === "blur") stateObj.blurred = true;
        if (fromSubmitOrBlur === "input") stateObj.touched = true;
        if (fromSubmitOrBlur === "invalid") {
          stateObj.touched = true;
          stateObj.blurred = true;
        }
        dirty.set(field, stateObj);
        if (stateObj.touched && stateObj.blurred) {
          const invalid = !field.validity.valid;
          field.classList.toggle("user-invalid-fallback", invalid);
          field.setAttribute("aria-invalid", invalid ? "true" : "false");
          linkError(field, invalid);
        }
      }
    };

    document.querySelectorAll("input, select, textarea").forEach((ctrl) => {
      ctrl.setAttribute("aria-invalid", "false");
    });

    document.addEventListener("blur", (e) => syncField(e.target, "blur"), true);
    document.addEventListener("input", (e) => {
      if (e.target.setCustomValidity) e.target.setCustomValidity("");
      syncField(e.target, "input");
    });
    document.addEventListener("change", (e) => syncField(e.target, "blur"), true);
    document.addEventListener("invalid", (e) => syncField(e.target, "invalid"), true);
  }

  function setupDialog() {
    const bindDialogClose = (dialog) => {
      if (!dialog) return;
      if (!("closedBy" in HTMLDialogElement.prototype)) {
        const outside = (e) => {
          const r = dialog.getBoundingClientRect();
          return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
        };
        let pressedOutside = false;
        dialog.addEventListener("pointerdown", (e) => {
          pressedOutside = outside(e);
        });
        dialog.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e)) dialog.close();
        });
      }
      dialog.addEventListener("close", () => {
        dialog.returnValue = "";
        if (state.pendingToasts.length > 0 && !isAnyModalOpen()) {
          const queued = state.pendingToasts.splice(0);
          for (const item of queued) {
            showToast(item.title, item.message, item.tone);
          }
        }
      });
    };
    bindDialogClose(els.detailDialog);
    bindDialogClose(els.confirmDialog);
  }

  function isAnyModalOpen() {
    return Boolean(
      (els.detailDialog && els.detailDialog.open) ||
      (els.confirmDialog && els.confirmDialog.open)
    );
  }

  function repositionToasts() {
    const items = Array.from(els.toastRegion.querySelectorAll(".toast-item"));
    let offset = 0;
    for (let i = items.length - 1; i >= 0; i--) {
      const node = items[i];
      node.style.setProperty("--toast-offset", `${offset}px`);
      offset += (node.offsetHeight || 60) + 8;
    }
  }

  function showToast(title, message, tone = "info") {
    if (isAnyModalOpen()) {
      state.pendingToasts.push({ title, message, tone });
      return;
    }

    const toast = el("div", "toast-item");
    toast.id = `toast-msg-${++state.toastSeq}`;
    toast.setAttribute("popover", "manual");
    toast.dataset.tone = tone;

    const row = el("div", "toast-row");
    const textWrap = el("div");
    textWrap.appendChild(el("p", "toast-title", title));
    textWrap.appendChild(el("p", "toast-msg", message));

    const closeBtn = el("button", "btn btn-secondary btn-xs", "关闭");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "关闭通知");
    closeBtn.setAttribute("popovertarget", toast.id);
    closeBtn.setAttribute("popovertargetaction", "hide");

    let dismissTimer = null;
    const removeToast = (moveFocus) => {
      if (dismissTimer) clearTimeout(dismissTimer);
      if (!toast.isConnected) return;
      const hadFocus = toast.contains(document.activeElement);
      const nextSibling = toast.nextElementSibling || toast.previousElementSibling;
      if (typeof toast.hidePopover === "function") {
        try { toast.hidePopover(); } catch {}
      }
      toast.remove();
      repositionToasts();
      if (moveFocus && hadFocus) {
        const nextBtn = nextSibling?.querySelector?.("button");
        if (nextBtn) nextBtn.focus();
      }
    };

    closeBtn.addEventListener("click", () => removeToast(true));
    toast.addEventListener("toggle", (ev) => {
      if (ev.newState === "closed" && toast.isConnected) {
        removeToast(true);
      }
    });

    row.appendChild(textWrap);
    row.appendChild(closeBtn);
    toast.appendChild(row);
    els.toastRegion.appendChild(toast);

    if (typeof toast.showPopover === "function") {
      try {
        toast.showPopover();
      } catch {
        toast.classList.add(":popover-open");
      }
    } else {
      toast.classList.add(":popover-open");
    }

    repositionToasts();
    if (typeof document.ariaNotify === "function") {
      try { document.ariaNotify(`${title}: ${message}`); } catch {}
    }
    els.announcer.textContent = `${title}: ${message}`;

    const scheduleAutoDismiss = () => {
      dismissTimer = setTimeout(() => {
        if (!toast.isConnected) return;
        if (toast.contains(document.activeElement)) {
          scheduleAutoDismiss();
          return;
        }
        removeToast(false);
      }, 6000);
    };
    scheduleAutoDismiss();
  }

  async function copyText(text, btn) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      if (btn) {
        const orig = btn.textContent;
        btn.textContent = "已复制";
        setTimeout(() => { btn.textContent = orig; }, 1600);
      }
      showToast("已复制到剪贴板", text, "success");
    } catch {
      showToast("复制失败", "请手动选中链接进行复制", "error");
    }
  }

  function switchTab(mode) {
    const isManual = mode === "manual";
    els.tabManual.classList.toggle("is-active", isManual);
    els.tabUpload.classList.toggle("is-active", !isManual);
    els.tabManual.setAttribute("aria-selected", isManual ? "true" : "false");
    els.tabUpload.setAttribute("aria-selected", !isManual ? "true" : "false");
    els.panelManual.hidden = !isManual;
    els.panelUpload.hidden = isManual;
  }

  function getSelectedQuoteMode() {
    return els.manualForm.querySelector('input[name="quote_mode"]:checked')?.value || "auto_source";
  }

  function getSelectedExpressFee() {
    const raw = els.manualForm.querySelector('input[name="express_fee"]:checked')?.value;
    const val = parseFloat(raw);
    return Number.isFinite(val) && val >= 0 ? val : 3;
  }

  function updateQuoteModeVisibility() {
    const mode = getSelectedQuoteMode();
    const isDirect = mode === "direct";
    const isAutoSource = mode === "auto_source";
    const isConfirmVariants = mode === "auto_source_confirm";
    const isManualCost = mode === "auto";
    const usesExpressFee = isAutoSource || isConfirmVariants;
    const needsWeight = isAutoSource || isManualCost;

    els.autoCalcSection.hidden = isDirect;
    els.directQuoteSection.hidden = !isDirect;
    if (els.expressFeeField) els.expressFeeField.hidden = !usesExpressFee;
    if (els.costCnyField) els.costCnyField.hidden = !isManualCost;
    if (els.weightField) els.weightField.hidden = !needsWeight;
    if (els.autoCalcGrid) els.autoCalcGrid.classList.toggle("single-col", isConfirmVariants);
    if (els.channelsDisclosure) els.channelsDisclosure.hidden = isConfirmVariants;
    if (els.btnDownloadPreviewXlsx) els.btnDownloadPreviewXlsx.hidden = usesExpressFee;

    els.costCny.required = isManualCost;
    els.weightVal.required = needsWeight;
    els.directPrice.required = isDirect;

    els.autoCalcSection.querySelectorAll("input, select").forEach((ctrl) => {
      if (isDirect) {
        ctrl.disabled = true;
      } else if (ctrl === els.costCny) {
        ctrl.disabled = !isManualCost;
      } else if (ctrl.name === "express_fee") {
        ctrl.disabled = !usesExpressFee;
      } else if (ctrl === els.weightVal || ctrl === els.weightUnit) {
        ctrl.disabled = !needsWeight;
      } else {
        ctrl.disabled = false;
      }
    });
    els.directQuoteSection.querySelectorAll("input, select").forEach((ctrl) => {
      ctrl.disabled = !isDirect;
    });
    refreshLiveQuote();
  }

  function updateWeightHint() {
    const val = parseFloat(els.weightVal.value);
    const unit = els.weightUnit.value;
    if (!Number.isFinite(val) || val <= 0) {
      els.weightHint.textContent = "≤2000g";
      return;
    }
    if (unit === "g") {
      els.weightHint.textContent = `= ${(val / 1000).toFixed(3)}kg`;
    } else {
      els.weightHint.textContent = `= ${(val * 1000).toFixed(0)}g`;
    }
  }

  async function refreshLiveQuote() {
    updateWeightHint();
    updateSummaryBadges();
    const mode = getSelectedQuoteMode();
    if (mode === "direct") return;
    if (mode === "auto_source_confirm") {
      const fee = getSelectedExpressFee();
      const pref = (els.channelPref?.value || "Aliexpress 普货").replace(/^线路:/, "");
      els.previewQuoteUsd.textContent = "分变体定重";
      els.previewChannel.textContent = pref;
      els.previewProfit.textContent = `马帮采完后弹窗填各规格重量并实时算价 · 国内快递 +¥${fee}`;
      els.previewChannelsBody.replaceChildren();
      state.latestQuoteCalc = null;
      return;
    }
    const isAutoSource = mode === "auto_source";
    const cost = isAutoSource ? 0 : parseFloat(els.costCny.value);
    const weight = parseFloat(els.weightVal.value);
    const margin = parseFloat(els.marginPct.value);
    const rate = parseFloat(els.exchangeRate.value);
    if (!Number.isFinite(cost) || cost < 0 || !Number.isFinite(weight) || weight <= 0 || !Number.isFinite(rate) || rate <= 0) {
      return;
    }
    try {
      const res = await fetch("/api/quote/calculate", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({
          cost_cny: cost,
          weight_value: weight,
          weight_unit: els.weightUnit.value,
          margin_pct: Number.isFinite(margin) ? margin : 20,
          exchange_rate: rate,
          country: els.countrySelect.value,
          preference: els.channelPref.value,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        els.previewQuoteUsd.textContent = "--";
        els.previewChannel.textContent = data.error || "参数超出范围";
        els.previewProfit.textContent = "--";
        els.previewChannelsBody.replaceChildren();
        state.latestQuoteCalc = null;
        return;
      }
      state.latestQuoteCalc = data;
      const rec = data.recommended;
      els.previewChannel.textContent = `${rec.channel} (${rec.logistics_attr})`;
      if (isAutoSource) {
        const fee = getSelectedExpressFee();
        els.previewQuoteUsd.textContent = "自动取价";
        els.previewProfit.textContent = `国际运费 ¥${Number(rec.freight_cny).toFixed(2)} · 国内快递 +¥${fee}（按1688价自动算）`;
      } else {
        els.previewQuoteUsd.textContent = `$${Number(rec.quote_usd).toFixed(2)}`;
        els.previewProfit.textContent = `运费 ¥${Number(rec.freight_cny).toFixed(2)} · 利 ¥${Number(rec.profit_cny).toFixed(2)}`;
      }

      const frag = document.createDocumentFragment();
      for (const ch of data.channels) {
        const tr = document.createElement("tr");
        if (ch.channel === rec.channel && ch.logistics_attr === rec.logistics_attr) {
          tr.className = "is-selected";
        }
        tr.appendChild(el("td", "", ch.channel));
        tr.appendChild(el("td", "", ch.logistics_attr));
        tr.appendChild(el("td", "mono", Number(ch.freight_cny).toFixed(2)));
        tr.appendChild(el("td", "mono", isAutoSource ? "-" : Number(ch.quote_usd).toFixed(2)));
        tr.appendChild(el("td", "mono", isAutoSource ? "-" : Number(ch.profit_cny).toFixed(2)));
        frag.appendChild(tr);
      }
      els.previewChannelsBody.replaceChildren(frag);
    } catch {
      // Ignore transient typing preview errors
    }
  }

  function scheduleQuotePreview() {
    clearTimeout(state.calcTimer);
    state.calcTimer = setTimeout(refreshLiveQuote, 160);
  }

  function populateDatalist(dlEl, values) {
    if (!dlEl || !Array.isArray(values) || values.length === 0) return;
    const frag = document.createDocumentFragment();
    for (const v of values) {
      const opt = document.createElement("option");
      opt.value = v;
      frag.appendChild(opt);
    }
    dlEl.replaceChildren(frag);
  }

  async function loadServerInfoAndConfig() {
    try {
      const [infoRes, cfgRes] = await Promise.all([
        fetch("/api/info"),
        fetch("/api/quote/config"),
      ]);
      if (infoRes.ok) {
        const info = await infoRes.json();
        const primaryUrl = info.lan_urls && info.lan_urls.length ? info.lan_urls[0] : window.location.origin;
        state.primaryLanUrl = primaryUrl;
        const workerTxt = info.max_concurrent_workers ? ` · 最多同时采 ${info.max_concurrent_workers} 个` : "";
        els.macEndpointInfo.textContent = `报价表：${info.template_name}${workerTxt}`;
        els.footerLanUrl.textContent = `访问地址：${primaryUrl}`;

        populateDatalist(els.shippingDatalist, info.shipping_templates);
        populateDatalist(els.categoryDatalist, info.category_presets);

        const missing = [];
        if (info.mabang_configured === false) missing.push("MABANG_COLLECT_URL");
        if (info.ak_configured === false) missing.push("AK_USERNAME / AK_PASSWORD");
        if (info.ak_frontend_configured === false) missing.push("AK_FRONTEND_EMAIL / AK_FRONTEND_PASSWORD");
        if (missing.length > 0 && els.configBanner && els.configBannerText) {
          els.configBannerText.textContent = `Mac 端 .env 尚未配置 ${missing.join("、")}，算价可正常使用，执行真实采集上架前请先补齐配置。`;
          els.configBanner.hidden = false;
        }
      }
      if (cfgRes.ok) {
        const cfg = await cfgRes.json();
        if (cfg.max_weight_g) state.maxWeightG = Number(cfg.max_weight_g);
        if (Array.isArray(cfg.countries) && cfg.countries.length) {
          const frag = document.createDocumentFragment();
          for (const c of cfg.countries) {
            const opt = el("option", "", c);
            opt.value = c;
            frag.appendChild(opt);
          }
          els.countrySelect.replaceChildren(frag);
          els.countrySelect.value = cfg.defaults?.country || cfg.countries[0];
        }
        if (Array.isArray(cfg.channels)) {
          for (const sel of [els.channelPref, els.uploadChannelPref]) {
            if (!sel) continue;
            sel.querySelectorAll('option[data-dynamic="1"]').forEach((n) => n.remove());
            for (const ch of cfg.channels) {
              const opt = el("option", "", `指定线路: ${ch}`);
              opt.value = `线路:${ch}`;
              opt.dataset.dynamic = "1";
              sel.appendChild(opt);
            }
          }
        }
      }
    } catch {
      // Keep defaults if offline
    }
  }

  function parseUrlsInput(rawText) {
    return rawText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
  }

  async function handleManualSubmit(e) {
    e.preventDefault();
    clearAlert(els.manualFeedback);
    els.sourceUrls.setCustomValidity("");

    const urls = parseUrlsInput(els.sourceUrls.value);
    const invalidUrl = urls.find((u) => !safeHttpUrl(u));
    if (urls.length === 0 || invalidUrl) {
      els.sourceUrls.setCustomValidity("请提供有效的 http/https 采集地址");
      els.manualForm.reportValidity();
      els.sourceUrls.focus();
      return;
    }

    els.manualForm.querySelectorAll("input, select").forEach((ctrl) => applyNumericCustomValidity(ctrl));
    if (!els.manualForm.checkValidity()) {
      const firstInvalid = els.manualForm.querySelector(":invalid");
      if (firstInvalid && els.advancedOptions && els.advancedOptions.contains(firstInvalid)) {
        els.advancedOptions.open = true;
      }
      els.manualForm.reportValidity();
      if (firstInvalid) firstInvalid.focus();
      return;
    }

    const mode = getSelectedQuoteMode();
    const clientName = getCurrentDeviceName();
    persistClientName(clientName);
    const shippingTpl = els.shippingTemplate.value.trim() || "普货 包邮";
    const category = els.akCategory.value.trim() || "自动判断";
    const note = els.taskNote.value.trim();

    const items = urls.map((url) => {
      if (mode === "direct") {
        const directItem = {
          url,
          quote_usd: parseFloat(els.directPrice.value),
          shipping_template: shippingTpl,
          category,
          note,
        };
        const dw = parseFloat(els.directWeightG?.value || "");
        if (Number.isFinite(dw) && dw > 0) {
          directItem.weight_value = dw;
          directItem.weight_unit = "g";
        }
        return directItem;
      }
      if (mode === "auto_source_confirm") {
        return {
          url,
          quote_mode: "auto_source_confirm",
          confirm_variants: true,
          domestic_shipping_cny: getSelectedExpressFee(),
          margin_pct: parseFloat(els.marginPct.value || "20"),
          exchange_rate: parseFloat(els.exchangeRate.value || "6.66"),
          country: els.countrySelect.value,
          preference: els.channelPref.value,
          shipping_template: shippingTpl,
          category,
          note,
        };
      }
      if (mode === "auto_source") {
        return {
          url,
          auto_source_cost: true,
          domestic_shipping_cny: getSelectedExpressFee(),
          weight_value: parseFloat(els.weightVal.value),
          weight_unit: els.weightUnit.value,
          margin_pct: parseFloat(els.marginPct.value || "20"),
          exchange_rate: parseFloat(els.exchangeRate.value || "6.66"),
          country: els.countrySelect.value,
          preference: els.channelPref.value,
          shipping_template: shippingTpl,
          category,
          note,
        };
      }
      return {
        url,
        cost_cny: parseFloat(els.costCny.value),
        weight_value: parseFloat(els.weightVal.value),
        weight_unit: els.weightUnit.value,
        margin_pct: parseFloat(els.marginPct.value || "20"),
        exchange_rate: parseFloat(els.exchangeRate.value || "6.66"),
        country: els.countrySelect.value,
        preference: els.channelPref.value,
        shipping_template: shippingTpl,
        category,
        note,
      };
    });

    els.btnSubmitManual.disabled = true;
    const oldText = els.btnSubmitManual.textContent;
    els.btnSubmitManual.textContent = "同步中...";

    try {
      const endpoint = items.length === 1 ? "/api/tasks" : "/api/tasks/batch";
      const bodyPayload =
        items.length === 1
          ? Object.assign({ client_name: clientName }, items[0])
          : { client_name: clientName, items };

      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify(bodyPayload),
      });
      const data = await res.json();
      if (!res.ok) {
        showAlert(els.manualFeedback, "error", data.error || "提交失败");
        return;
      }

      const count = items.length === 1 ? 1 : (data.created?.length || items.length);
      const firstId = items.length === 1 ? data.task?.task_id : data.created?.[0]?.task_id;
      showAlert(els.manualFeedback, "success", `已提交 (${count} 条 · ${firstId})`);
      els.sourceUrls.value = "";
      await fetchTasks();
    } catch (err) {
      showAlert(els.manualFeedback, "error", `提交失败: ${err.message}`);
    } finally {
      els.btnSubmitManual.disabled = false;
      els.btnSubmitManual.textContent = oldText;
    }
  }

  async function downloadPreviewXlsx() {
    clearAlert(els.manualFeedback);
    const cost = parseFloat(els.costCny.value);
    const weight = parseFloat(els.weightVal.value);
    const margin = parseFloat(els.marginPct.value || "20");
    const rate = parseFloat(els.exchangeRate.value || "6.66");
    const urls = parseUrlsInput(els.sourceUrls.value);
    try {
      const res = await fetch("/api/quote/export-preview.xlsx", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({
          url: urls[0] || "",
          cost_cny: cost,
          weight_value: weight,
          weight_unit: els.weightUnit.value,
          margin_pct: margin,
          exchange_rate: rate,
          country: els.countrySelect.value,
          preference: els.channelPref.value,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showAlert(els.manualFeedback, "error", err.error || "生成报价单失败");
        return;
      }
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = "自动填充报价单_新报价表.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
    } catch (err) {
      showAlert(els.manualFeedback, "error", `生成报价单失败: ${err.message}`);
    }
  }

  async function parseSelectedFile() {
    clearAlert(els.uploadFeedback);
    const file = els.uploadFileInput.files?.[0];
    if (!file) {
      els.uploadFileInput.setCustomValidity("请先选择报价表文件");
      els.uploadForm.reportValidity();
      return;
    }

    const fd = new FormData();
    fd.append("file", file);
    fd.append("original_filename", file.name);
    if (els.uploadFallbackUrl.value.trim()) {
      fd.append("fallback_url", els.uploadFallbackUrl.value.trim());
    }
    if (els.uploadChannelPref?.value) {
      fd.append("preference", els.uploadChannelPref.value);
    }
    if (els.uploadShippingTemplate?.value.trim()) {
      fd.append("shipping_template", els.uploadShippingTemplate.value.trim());
    }
    if (els.uploadCategory?.value.trim()) {
      fd.append("category", els.uploadCategory.value.trim());
    }

    els.btnParseFile.disabled = true;
    els.btnParseFile.textContent = "解析中...";
    try {
      const res = await fetch("/api/quote/parse-file", {
        method: "POST",
        body: fd,
      });
      const data = await res.json();
      if (!res.ok) {
        state.parsedUploadItems = [];
        showAlert(els.uploadFeedback, "error", data.error || "解析文件失败");
        els.btnSubmitBatch.disabled = true;
        els.uploadPreviewArea.hidden = true;
        return;
      }

      state.parsedUploadItems = data.items || [];
      els.parsedCount.textContent = String(state.parsedUploadItems.length);

      const frag = document.createDocumentFragment();
      let missingUrlCount = 0;
      for (const it of state.parsedUploadItems) {
        const tr = document.createElement("tr");
        tr.appendChild(el("td", "mono", String(it.row_index ?? "-")));

        const urlCell = el("td");
        if (safeHttpUrl(it.url)) {
          const a = el("a", "url-truncate", it.url);
          a.href = safeHttpUrl(it.url);
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          urlCell.appendChild(a);
        } else {
          missingUrlCount += 1;
          urlCell.appendChild(el("span", "sub-meta", "缺少链接（请在上方补充）"));
        }
        tr.appendChild(urlCell);

        const cwText = it.cost_cny != null && it.weight_g != null ? `¥${it.cost_cny}/${it.weight_g}g` : "直接报价";
        tr.appendChild(el("td", "mono", cwText));
        tr.appendChild(el("td", "mono", `$${Number(it.quote_usd).toFixed(2)}`));
        tr.appendChild(el("td", "", it.channel || "-"));
        frag.appendChild(tr);
      }
      els.uploadPreviewBody.replaceChildren(frag);
      els.uploadPreviewArea.hidden = false;

      const warnSuffix = Array.isArray(data.warnings) && data.warnings.length ? `（${data.warnings.join("；")}）` : "";
      if (missingUrlCount > 0) {
        els.btnSubmitBatch.disabled = true;
        showAlert(els.uploadFeedback, "info", `已解析 ${state.parsedUploadItems.length} 条，${missingUrlCount} 条缺少链接，请补充后重新解析。${warnSuffix}`);
      } else {
        els.btnSubmitBatch.disabled = state.parsedUploadItems.length === 0;
        showAlert(els.uploadFeedback, "success", `解析成功（${state.parsedUploadItems.length} 条）${warnSuffix}`);
      }
    } catch (err) {
      state.parsedUploadItems = [];
      els.btnSubmitBatch.disabled = true;
      els.uploadPreviewArea.hidden = true;
      showAlert(els.uploadFeedback, "error", `解析失败: ${err.message}`);
    } finally {
      els.btnParseFile.disabled = false;
      els.btnParseFile.textContent = "解析预览";
    }
  }

  async function handleBatchUploadSubmit(e) {
    e.preventDefault();
    if (!state.parsedUploadItems.length) return;
    els.btnSubmitBatch.disabled = true;
    const oldText = els.btnSubmitBatch.textContent;
    els.btnSubmitBatch.textContent = "同步中...";

    try {
      const clientName = getCurrentDeviceName();
      persistClientName(clientName);
      const res = await fetch("/api/tasks/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({
          client_name: clientName,
          items: state.parsedUploadItems.map((it) => ({
            url: it.url,
            cost_cny: it.cost_cny,
            weight_value: it.weight_g,
            weight_unit: "g",
            margin_pct: it.margin_pct,
            exchange_rate: it.exchange_rate,
            country: it.country,
            preference: it.preference,
            quote_usd: it.quote_usd,
            freight_cny: it.freight_cny,
            profit_cny: it.profit_cny,
            channel: it.channel,
            logistics_attr: it.logistics_attr,
            quote_source: it.quote_source,
            shipping_template: it.shipping_template,
            category: it.category,
            note: it.note,
          })),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        showAlert(els.uploadFeedback, "error", data.error || "批量提交失败");
        els.btnSubmitBatch.disabled = false;
        return;
      }

      showAlert(els.uploadFeedback, "success", `已提交 ${data.created?.length || 0} 条任务`);
      state.parsedUploadItems = [];
      els.uploadPreviewArea.hidden = true;
      els.uploadFileInput.value = "";
      els.dropzoneLabel.textContent = "选择或拖入报价表";
      await fetchTasks();
    } catch (err) {
      showAlert(els.uploadFeedback, "error", `批量提交失败: ${err.message}`);
      els.btnSubmitBatch.disabled = false;
    } finally {
      els.btnSubmitBatch.textContent = oldText;
    }
  }

  function statusLabel(status) {
    switch (status) {
      case "QUEUED": return "排队中";
      case "PROCESSING": return "采集中";
      case "WAITING_CONFIRM": return "待确认重价";
      case "SUCCESS": return "已上架";
      case "FAILED": return "异常";
      case "CANCELLED": return "已取消";
      default: return status || "-";
    }
  }

  function shortTime(ts) {
    if (!ts || typeof ts !== "string") return "";
    return ts.length >= 16 ? ts.slice(5, 16) : ts;
  }

  function createThumbPlaceholderSvg() {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.7");
    svg.setAttribute("aria-hidden", "true");
    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", "3");
    rect.setAttribute("y", "4");
    rect.setAttribute("width", "18");
    rect.setAttribute("height", "16");
    rect.setAttribute("rx", "2.5");
    const circ = document.createElementNS(ns, "circle");
    circ.setAttribute("cx", "8.5");
    circ.setAttribute("cy", "9.5");
    circ.setAttribute("r", "1.5");
    const poly = document.createElementNS(ns, "path");
    poly.setAttribute("d", "M21 15l-4.5-4.5L7 20");
    svg.appendChild(rect);
    svg.appendChild(circ);
    svg.appendChild(poly);
    return svg;
  }

  function taskThumbPath(t) {
    if (!t || !t.task_id) return "";
    const fname = t.thumbnail_file ? String(t.thumbnail_file).trim() : "";
    const rawImg = t.product_image ? String(t.product_image).trim() : "";
    if (!fname && !rawImg) return "";
    return `/api/tasks/${encodeURIComponent(t.task_id)}/thumbnail?v=${encodeURIComponent(fname || "1")}`;
  }

  function syncOwnerFilterOptions() {
    if (!els.ownerFilter) return;
    const myName = getCurrentDeviceName();
    const isArchivedView = state.statusFilter === "ARCHIVED";
    const scopedPool = state.tasks.filter((t) => (isArchivedView ? Boolean(t.archived) : !t.archived));
    const counts = new Map();
    for (const t of scopedPool) {
      const owner = (t.client_name || "").trim() || "未命名";
      counts.set(owner, (counts.get(owner) || 0) + 1);
    }
    const myCount = counts.get(myName) || 0;
    const frag = document.createDocumentFragment();

    const optAll = el("option", "", `全部设备 (${scopedPool.length})`);
    optAll.value = "ALL";
    frag.appendChild(optAll);

    const optMine = el("option", "", `只看我的 · ${myName} (${myCount})`);
    optMine.value = "__MINE__";
    frag.appendChild(optMine);

    const sortedOwners = Array.from(counts.keys()).sort((a, b) => a.localeCompare(b, "zh-CN"));
    for (const owner of sortedOwners) {
      const opt = el("option", "", `${owner} (${counts.get(owner)})`);
      opt.value = owner;
      frag.appendChild(opt);
    }
    els.ownerFilter.replaceChildren(frag);

    if (state.ownerFilter !== "ALL" && state.ownerFilter !== "__MINE__" && !counts.has(state.ownerFilter)) {
      state.ownerFilter = "ALL";
    }
    els.ownerFilter.value = state.ownerFilter;
  }

  function renderTasks() {
    syncOwnerFilterOptions();
    const myName = getCurrentDeviceName();
    const q = state.filterQuery.trim().toLowerCase();
    const sf = state.statusFilter;
    const of = state.ownerFilter;

    const ownerScoped = state.tasks.filter((t) => {
      const owner = (t.client_name || "").trim() || "未命名";
      if (of === "__MINE__") return owner === myName;
      if (of !== "ALL") return owner === of;
      return true;
    });

    const activeScope = ownerScoped.filter((t) => !t.archived);
    const archivedScope = ownerScoped.filter((t) => Boolean(t.archived));
    if (els.filterChipArchived) {
      els.filterChipArchived.textContent = archivedScope.length > 0 ? `已归档 (${archivedScope.length})` : "已归档";
    }

    const baseList = sf === "ARCHIVED" ? archivedScope : activeScope;
    const filtered = baseList.filter((t) => {
      if (sf === "ACTIVE" && t.status !== "QUEUED" && t.status !== "PROCESSING" && t.status !== "WAITING_CONFIRM") return false;
      if (sf === "SUCCESS" && t.status !== "SUCCESS") return false;
      if (sf === "FAILED" && t.status !== "FAILED") return false;
      if (sf === "CANCELLED" && t.status !== "CANCELLED") return false;
      if (!q) return true;
      const hay = [
        t.task_id,
        t.client_name,
        t.product_title,
        t.translated_title,
        t.url,
        t.main_sku,
        t.ak_frontend_url,
        t.status,
        t.channel,
        t.note,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });

    const total = activeScope.length;
    const waitingConfirm = activeScope.filter((t) => t.status === "WAITING_CONFIRM").length;
    const active = activeScope.filter((t) => t.status === "QUEUED" || t.status === "PROCESSING").length;
    const success = activeScope.filter((t) => t.status === "SUCCESS").length;
    const failed = activeScope.filter((t) => t.status === "FAILED").length;
    const scopePrefix = of === "__MINE__" ? `${myName}：` : (of !== "ALL" ? `${of}：` : "");
    const waitPart = waitingConfirm > 0 ? ` · 待确认 ${waitingConfirm}` : "";
    const archPart = archivedScope.length > 0 ? ` · 已归档 ${archivedScope.length}` : "";
    els.queueStatsSummary.textContent = `${scopePrefix}共 ${total} · 进行中 ${active}${waitPart} · 已上架 ${success} · 异常 ${failed}${archPart}`;

    if (els.btnArchiveCompleted) {
      const showBatchArch = sf !== "ARCHIVED" && success > 0;
      els.btnArchiveCompleted.hidden = !showBatchArch;
      if (!showBatchArch || els.btnArchiveCompleted.dataset.armed !== "1") {
        els.btnArchiveCompleted.dataset.armed = "0";
        els.btnArchiveCompleted.className = "btn btn-secondary btn-xs";
        els.btnArchiveCompleted.textContent = success > 0 ? `归档已上架 (${success})` : "归档已上架";
      } else {
        els.btnArchiveCompleted.textContent = `确认归档 ${success} 条`;
      }
    }

    if (filtered.length === 0) {
      const tr = document.createElement("tr");
      const emptyMsg = sf === "ARCHIVED"
        ? "暂无已归档任务"
        : (activeScope.length === 0 && archivedScope.length > 0
          ? "当前列表已清空，可在「已归档」中查看历史记录"
          : (state.tasks.length === 0 ? "暂无任务，在左侧粘贴链接即可提交" : "没有匹配当前筛选条件的任务"));
      const td = el("td", "empty-cell", emptyMsg);
      td.colSpan = 4;
      tr.appendChild(td);
      els.tasksTbody.replaceChildren(tr);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const t of filtered) {
      const tr = document.createElement("tr");
      if (t.archived) tr.className = "is-archived";
      const ownerName = (t.client_name || "").trim() || "未命名";
      const isMine = ownerName === myName;

      // Col 1: 1688 Cover Thumbnail + Task ID + Owner + Platform + Title + Source URL + Time
      const th = el("th");
      th.scope = "row";
      const wrap = el("div", "task-item-wrap");

      const thumbSrc = taskThumbPath(t);
      const thumbBtn = el("button", thumbSrc ? "task-thumb-btn" : "task-thumb-btn task-thumb-empty");
      thumbBtn.type = "button";
      thumbBtn.title = thumbSrc ? "点击查看商品首图与明细" : "暂未采集到商品首图，点击查看明细";
      thumbBtn.setAttribute("aria-label", `查看任务 ${t.task_id || ""} 商品图片与明细`);
      thumbBtn.addEventListener("click", () => openTaskDetail(t));
      if (thumbSrc) {
        const img = el("img", "task-thumb-img");
        img.src = thumbSrc;
        img.alt = t.product_title || t.translated_title || `任务 ${t.task_id} 首图`;
        img.loading = "lazy";
        img.addEventListener("error", () => {
          thumbBtn.classList.add("task-thumb-empty");
          thumbBtn.replaceChildren(createThumbPlaceholderSvg());
        });
        thumbBtn.appendChild(img);
      } else {
        thumbBtn.appendChild(createThumbPlaceholderSvg());
      }
      wrap.appendChild(thumbBtn);

      const infoCol = el("div", "task-info-col");
      const idLine = el("div", "task-id-line mono");
      idLine.appendChild(document.createTextNode(t.task_id || ""));
      const ownerBadge = el("span", isMine ? "owner-tag is-mine" : "owner-tag", ownerName);
      ownerBadge.title = `提交人/设备: ${ownerName}`;
      idLine.appendChild(ownerBadge);
      idLine.appendChild(el("span", "platform-tag", t.platform || "other"));
      infoCol.appendChild(idLine);

      const displayTitle = (t.product_title || t.translated_title || "").trim();
      if (displayTitle) {
        const titleEl = el("span", "task-product-title", displayTitle);
        titleEl.title = displayTitle;
        infoCol.appendChild(titleEl);
      }

      const safeSrc = safeHttpUrl(t.url);
      if (safeSrc) {
        const a = el("a", "url-truncate", t.url);
        a.href = safeSrc;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.title = t.url;
        infoCol.appendChild(a);
      } else {
        infoCol.appendChild(el("span", "url-truncate", t.url || "-"));
      }
      infoCol.appendChild(el("span", "sub-meta", shortTime(t.updated_at)));
      wrap.appendChild(infoCol);
      th.appendChild(wrap);
      tr.appendChild(th);

      // Col 2: Quote + Cost/Weight + Channel
      const tdQuote = el("td", "mono");
      tdQuote.dataset.label = "报价";
      const isWaitingConfirm = t.status === "WAITING_CONFIRM";
      const isConfirmPending = t.quote_source === "auto_1688_confirm_pending" && !(Number(t.quote_usd) > 0);
      const isPendingPrice = (t.quote_source === "auto_1688_pending" || isConfirmPending) && !(Number(t.quote_usd) > 0);
      const vr = t.result?.variant_price_range;
      const hasMultiPrice = !!(
        vr &&
        vr.min_usd != null &&
        vr.max_usd != null &&
        Number(vr.min_usd) !== Number(vr.max_usd)
      );
      const hasMultiWeight = !!(
        vr &&
        vr.min_weight_g != null &&
        vr.max_weight_g != null &&
        Number(vr.min_weight_g) !== Number(vr.max_weight_g)
      );
      const weightDisp = hasMultiWeight
        ? `${Number(vr.min_weight_g).toFixed(0)}~${Number(vr.max_weight_g).toFixed(0)}g`
        : (t.weight_g != null ? `${Number(t.weight_g).toFixed(0)}g` : "");
      const priceLabel = isWaitingConfirm
        ? "待确认重价"
        : isConfirmPending
          ? "分变体定重"
          : isPendingPrice
            ? "待取1688价"
            : hasMultiPrice
              ? `$${Number(vr.min_usd).toFixed(2)}~$${Number(vr.max_usd).toFixed(2)}`
              : `$${Number(t.quote_usd).toFixed(2)}`;
      tdQuote.appendChild(el("div", "quote-cell-price", priceLabel));
      if (isWaitingConfirm) {
        const pvCount = Array.isArray(t.result?.pending_variants) ? t.result.pending_variants.length : 0;
        const feeVal = Number(t.domestic_shipping_cny || 0);
        tdQuote.appendChild(el("span", "sub-meta", `${pvCount > 0 ? `${pvCount}规格 · ` : ""}快递+¥${feeVal}`));
      } else if (isPendingPrice) {
        const feeVal = Number(t.domestic_shipping_cny || 0);
        const wTxt = weightDisp || "采后填重";
        tdQuote.appendChild(el("span", "sub-meta", `快递+¥${feeVal} · ${wTxt}`));
      } else if (hasMultiPrice && weightDisp) {
        const feeVal = Number(t.domestic_shipping_cny || 0);
        const rangeTxt = vr.min_cost_cny != null && vr.max_cost_cny != null
          ? (feeVal > 0 ? `¥${Number(vr.min_cost_cny)}~¥${Number(vr.max_cost_cny)}+¥${feeVal}` : `¥${Number(vr.min_cost_cny)}~¥${Number(vr.max_cost_cny)}`)
          : `多规格分价`;
        tdQuote.appendChild(el("span", "sub-meta", `${rangeTxt} · ${weightDisp}`));
      } else if (t.source_cost_cny != null && weightDisp) {
        const feeVal = Number(t.domestic_shipping_cny || 0);
        const costTxt = feeVal > 0 ? `¥${Number(t.source_cost_cny)}+¥${feeVal}` : `¥${Number(t.source_cost_cny)}`;
        tdQuote.appendChild(el("span", "sub-meta", `${costTxt} · ${weightDisp}`));
      } else if (t.cost_cny != null && weightDisp) {
        tdQuote.appendChild(el("span", "sub-meta", `¥${Number(t.cost_cny).toFixed(0)} · ${weightDisp}`));
      } else if (weightDisp) {
        tdQuote.appendChild(el("span", "sub-meta", `直接报价 · ${weightDisp}`));
      } else {
        tdQuote.appendChild(el("span", "sub-meta", "直接报价"));
      }
      if (t.channel) {
        tdQuote.appendChild(el("span", "sub-meta", t.channel));
      }
      tr.appendChild(tdQuote);

      // Col 3: Status & Stage / Error
      const tdStatus = el("td");
      tdStatus.dataset.label = "状态";
      tdStatus.appendChild(el("span", `status-badge status-${t.status}`, statusLabel(t.status)));
      const msgText = t.error ? t.error : (t.stage_message || "");
      const msgEl = el("span", "sub-meta stage-clamp", msgText);
      if (msgText) msgEl.title = msgText;
      tdStatus.appendChild(msgEl);
      tr.appendChild(tdStatus);

      // Col 4: AK Link + Actions
      const tdAk = el("td");
      tdAk.dataset.label = "AK 链接与操作";
      const akBox = el("div", "ak-link-box");
      if (t.main_sku) {
        akBox.appendChild(el("span", "sku-line mono", `SKU: ${t.main_sku}`));
      }
      const akUrl = safeHttpUrl(t.ak_frontend_url || t.ak_direct_url);
      if (akUrl) {
        const akAnchor = el("a", "url-truncate", akUrl);
        akAnchor.href = akUrl;
        akAnchor.target = "_blank";
        akAnchor.rel = "noopener noreferrer";
        akAnchor.title = akUrl;
        akBox.appendChild(akAnchor);
      }

      const actions = el("div", "ak-actions-inline");
      const canConfirmVariants = Boolean(
        (t.status === "WAITING_CONFIRM" || t.status === "FAILED") &&
        t.result?.mabang_snapshot?.main_sku
      );
      if (canConfirmVariants) {
        const confirmBtn = el("button", "btn btn-primary btn-xs", "确认重价");
        confirmBtn.type = "button";
        confirmBtn.addEventListener("click", () => openConfirmVariantsModal(t));
        actions.appendChild(confirmBtn);
      }
      if (akUrl) {
        const copyBtn = el("button", "btn btn-primary btn-xs", "复制 AK 链接");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => copyText(akUrl, copyBtn));
        actions.appendChild(copyBtn);
      }
      if (t.status === "QUEUED" || t.status === "PROCESSING" || t.status === "WAITING_CONFIRM") {
        const cancelBtn = el("button", "btn btn-secondary btn-xs", "取消");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => cancelTask(t.task_id, cancelBtn));
        actions.appendChild(cancelBtn);
      }
      if (t.status === "FAILED" || t.status === "CANCELLED") {
        const retryBtn = el("button", "btn btn-primary btn-xs", "重试");
        retryBtn.type = "button";
        retryBtn.addEventListener("click", () => retryTask(t.task_id));
        actions.appendChild(retryBtn);
      }

      const detailBtn = el("button", "btn btn-secondary btn-xs", "明细");
      detailBtn.type = "button";
      detailBtn.addEventListener("click", () => openTaskDetail(t));
      actions.appendChild(detailBtn);

      const dlQuote = el("a", "btn btn-secondary btn-xs", "报价单");
      dlQuote.href = `/api/tasks/${encodeURIComponent(t.task_id)}/quote.xlsx`;
      dlQuote.setAttribute("download", `报价单_${t.task_id}.xlsx`);
      actions.appendChild(dlQuote);

      if (t.archived) {
        const unarchBtn = el("button", "btn btn-primary btn-xs", "还原");
        unarchBtn.type = "button";
        unarchBtn.addEventListener("click", () => setTaskArchived(t.task_id, false));
        actions.appendChild(unarchBtn);
      } else if (t.status === "SUCCESS" || t.status === "FAILED" || t.status === "CANCELLED") {
        const archBtn = el("button", "btn btn-secondary btn-xs", "归档");
        archBtn.type = "button";
        archBtn.addEventListener("click", () => setTaskArchived(t.task_id, true));
        actions.appendChild(archBtn);
      }

      if (t.status !== "PROCESSING") {
        const delBtn = el("button", "btn btn-danger-ghost btn-xs", "删除");
        delBtn.type = "button";
        let confirmTimer = null;
        delBtn.addEventListener("click", () => {
          if (delBtn.dataset.armed === "1") {
            clearTimeout(confirmTimer);
            deleteTask(t.task_id);
            return;
          }
          delBtn.dataset.armed = "1";
          delBtn.textContent = "确认删除";
          delBtn.className = "btn btn-danger-confirm btn-xs";
          confirmTimer = setTimeout(() => {
            if (!delBtn.isConnected) return;
            delBtn.dataset.armed = "0";
            delBtn.textContent = "删除";
            delBtn.className = "btn btn-danger-ghost btn-xs";
          }, 3000);
        });
        actions.appendChild(delBtn);
      }

      akBox.appendChild(actions);
      tdAk.appendChild(akBox);
      tr.appendChild(tdAk);

      frag.appendChild(tr);
    }
    els.tasksTbody.replaceChildren(frag);
  }

  async function openTaskDetail(task) {
    els.detailTitle.textContent = `任务明细 · ${task.task_id}`;
    const body = els.detailBody;
    body.replaceChildren();

    const heroThumb = taskThumbPath(task);
    if (heroThumb || task.product_title) {
      const hero = el("div", "detail-product-hero");
      if (heroThumb) {
        const aHero = el("a", "detail-hero-link");
        aHero.href = heroThumb;
        aHero.target = "_blank";
        aHero.rel = "noopener noreferrer";
        aHero.title = "在新标签页查看大图";
        const img = el("img", "detail-hero-img");
        img.src = heroThumb;
        img.alt = task.product_title || task.translated_title || `任务 ${task.task_id} 首图`;
        aHero.appendChild(img);
        hero.appendChild(aHero);
      }
      const meta = el("div", "detail-hero-meta");
      meta.appendChild(el("p", "detail-hero-title", task.product_title || task.translated_title || `任务 ${task.task_id}`));
      const subParts = [];
      if (task.translated_title && task.translated_title !== task.product_title) subParts.push(task.translated_title);
      if (task.main_sku) subParts.push(`SKU: ${task.main_sku}`);
      if (subParts.length) {
        meta.appendChild(el("p", "detail-hero-sub mono", subParts.join(" · ")));
      }
      hero.appendChild(meta);
      body.appendChild(hero);
    }

    const grid = el("dl", "detail-grid");
    const isPendingPrice = task.quote_source === "auto_1688_pending" && !(Number(task.quote_usd) > 0);
    const vr = task.result?.variant_price_range;
    const hasMultiPrice = !!(
      vr &&
      vr.min_usd != null &&
      vr.max_usd != null &&
      Number(vr.min_usd) !== Number(vr.max_usd)
    );
    let costWeightText = "直接报价";
    if (hasMultiPrice && task.weight_g != null) {
      const fee = Number(task.domestic_shipping_cny || 0);
      costWeightText = fee > 0
        ? `1688 ¥${vr.min_cost_cny}~¥${vr.max_cost_cny} + 快递 ¥${fee} / ${task.weight_g}g`
        : `1688 ¥${vr.min_cost_cny}~¥${vr.max_cost_cny} / ${task.weight_g}g`;
    } else if (task.source_cost_cny != null && task.weight_g != null) {
      const fee = Number(task.domestic_shipping_cny || 0);
      costWeightText = fee > 0
        ? `1688 ¥${task.source_cost_cny} + 快递 ¥${fee} = ¥${task.cost_cny} / ${task.weight_g}g`
        : `1688 ¥${task.source_cost_cny} / ${task.weight_g}g`;
    } else if (task.cost_cny != null && task.weight_g != null) {
      costWeightText = `¥${task.cost_cny} / ${task.weight_g}g`;
    } else if (isPendingPrice && task.weight_g != null) {
      costWeightText = `待取1688价 + 快递 ¥${Number(task.domestic_shipping_cny || 0)} / ${task.weight_g}g`;
    } else if (task.weight_g != null) {
      costWeightText = `直接报价 / ${task.weight_g}g`;
    }
    const detailQuoteText = isPendingPrice
      ? "待获取 1688 价格"
      : hasMultiPrice
        ? `$${Number(vr.min_usd).toFixed(2)} ~ $${Number(vr.max_usd).toFixed(2)} (${vr.distinct_count || ""}档分价)`
        : `$${Number(task.quote_usd).toFixed(2)}`;
    const pairs = [
      ["提交设备", task.client_name || "-", false],
      ["状态", `${statusLabel(task.status)} · ${task.stage_message || ""}`, false],
      ["报价 ($)", detailQuoteText, false],
      ["成本 / 克重", costWeightText, false],
      ["选定渠道", task.channel ? `${task.channel} (${task.logistics_attr || ""})` : "-", false],
      ["运费模板 / 分类", `${task.shipping_template || "-"} · ${task.category || "自动判断"}`, false],
      ["主 SKU", task.main_sku || "未生成", false],
      ["AK 商品 ID", task.ak_product_id || "-", false],
      ["采集源地址", task.url || "-", true],
      ["AK 前台链接", task.ak_frontend_url || task.ak_direct_url || "尚未生成", true],
    ];
    if (task.product_title) {
      pairs.push(["中文标题", task.product_title, true]);
    }
    if (task.translated_title) {
      pairs.push(["英文标题", task.translated_title, true]);
    }
    if (task.note) {
      pairs.push(["备注", task.note, true]);
    }
    if (task.error) {
      pairs.push(["异常信息", task.error, true]);
    }
    if (task.archived && task.archived_at) {
      pairs.push(["归档时间", task.archived_at, false]);
    }

    for (const [k, v, full] of pairs) {
      const item = el("div", full ? "detail-item detail-item-full" : "detail-item");
      item.appendChild(el("dt", "detail-label", k));
      const dd = el("dd", "detail-val mono");
      dd.style.margin = "0";
      if ((k === "AK 前台链接" || k === "采集源地址") && safeHttpUrl(v)) {
        const a = el("a", "", v);
        a.href = safeHttpUrl(v);
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        dd.appendChild(a);
      } else {
        dd.textContent = String(v);
      }
      item.appendChild(dd);
      grid.appendChild(item);
    }
    body.appendChild(grid);

    if (task.status === "FAILED") {
      const shotWrap = el("div", "field");
      const shotLabel = el("span", "detail-label", "故障现场截图");
      const img = el("img", "error-shot-img");
      img.alt = `任务 ${task.task_id} 故障截图`;
      img.src = `/api/tasks/${encodeURIComponent(task.task_id)}/error-screenshot?t=${Date.now()}`;
      img.addEventListener("error", () => shotWrap.remove());
      shotWrap.appendChild(shotLabel);
      shotWrap.appendChild(img);
      body.appendChild(shotWrap);
    }

    const variantQuotes = Array.isArray(task.result?.variant_quotes) ? task.result.variant_quotes : [];
    const distinctVariantPrices = new Set(variantQuotes.map((v) => Number(v.quote_usd || 0).toFixed(2)));
    const distinctVariantWeights = new Set(variantQuotes.filter((v) => v.weight_g != null).map((v) => String(v.weight_g)));
    if (variantQuotes.length > 0 && (distinctVariantPrices.size > 1 || distinctVariantWeights.size > 1)) {
      const hasPerVarWeight = variantQuotes.some((v) => v.weight_g != null && Number(v.weight_g) > 0);
      body.appendChild(el("p", "detail-label", `各规格分开报价（共 ${variantQuotes.length} 个规格 / ${distinctVariantPrices.size} 档价）`));
      const vWrap = el("div", "mini-table-wrap");
      vWrap.style.maxHeight = "240px";
      vWrap.style.overflowY = "auto";
      const vTbl = el("table", "mini-table");
      const vThead = el("thead");
      const vHtr = el("tr");
      const vHeaders = hasPerVarWeight
        ? ["规格 / SKU", "1688价(¥)", "含快递(¥)", "重量(g)", "AK售价($)"]
        : ["规格 / SKU", "1688价(¥)", "含快递(¥)", "AK售价($)"];
      for (const h of vHeaders) {
        const th = el("th", "", h);
        th.scope = "col";
        vHtr.appendChild(th);
      }
      vThead.appendChild(vHtr);
      vTbl.appendChild(vThead);

      const vTb = el("tbody");
      for (const vq of variantQuotes) {
        const r = el("tr");
        const attrsText = Array.isArray(vq.attrs) && vq.attrs.length ? vq.attrs.join(" / ") : "";
        const skuText = vq.sku ? String(vq.sku) : "";
        const label = attrsText && skuText ? `${attrsText} (${skuText})` : (attrsText || skuText || "-");
        r.appendChild(el("td", "", label));
        r.appendChild(el("td", "mono", Number(vq.cost_cny || 0).toFixed(2)));
        r.appendChild(el("td", "mono", Number(vq.total_cost_cny || 0).toFixed(2)));
        if (hasPerVarWeight) {
          r.appendChild(el("td", "mono", vq.weight_g != null ? `${Number(vq.weight_g)}g` : "-"));
        }
        const priceSuffix = vq.manual_price ? " (手改)" : "";
        r.appendChild(el("td", "mono", `$${Number(vq.quote_usd || 0).toFixed(2)}${priceSuffix}`));
        vTb.appendChild(r);
      }
      vTbl.appendChild(vTb);
      vWrap.appendChild(vTbl);
      body.appendChild(vWrap);
    }

    if (task.cost_cny != null && task.weight_g != null) {
      try {
        const res = await fetch("/api/quote/calculate", {
          method: "POST",
          headers: { "Content-Type": "application/json; charset=utf-8" },
          body: JSON.stringify({
            cost_cny: task.cost_cny,
            weight_value: task.weight_g,
            weight_unit: "g",
            margin_pct: task.margin_pct ?? 20,
            exchange_rate: task.exchange_rate ?? 6.66,
            country: task.country || "巴西",
            preference: task.preference || "Aliexpress 普货",
          }),
        });
        if (res.ok) {
          const calc = await res.json();
          body.appendChild(el("p", "detail-label", "各线路报价明细"));
          const wrap = el("div", "mini-table-wrap");
          const tbl = el("table", "mini-table");
          const thead = el("thead");
          const htr = el("tr");
          for (const h of ["物流线路", "属性", "运费(CNY)", "报价($)", "利润(CNY)"]) {
            const th = el("th", "", h);
            th.scope = "col";
            htr.appendChild(th);
          }
          thead.appendChild(htr);
          tbl.appendChild(thead);

          const tb = el("tbody");
          for (const ch of calc.channels) {
            const r = el("tr");
            if (ch.channel === task.channel) r.className = "is-selected";
            r.appendChild(el("td", "", ch.channel));
            r.appendChild(el("td", "", ch.logistics_attr));
            r.appendChild(el("td", "mono", Number(ch.freight_cny).toFixed(2)));
            r.appendChild(el("td", "mono", Number(ch.quote_usd).toFixed(2)));
            r.appendChild(el("td", "mono", Number(ch.profit_cny).toFixed(2)));
            tb.appendChild(r);
          }
          tbl.appendChild(tb);
          wrap.appendChild(tbl);
          body.appendChild(wrap);
        }
      } catch {}
    }

    els.detailDialog.showModal();
  }

  // ---------------- Confirm Per-Variant Weights & Prices Modal ----------------
  const confirmModalState = {
    task: null,
    rows: [],
    groupDim: -1,
    grouped: true,
    calcTimer: null,
    calcSeq: 0,
  };

  function detectWeightGroupDim(variants) {
    if (!Array.isArray(variants) || variants.length < 2) return -1;
    const minCols = Math.min(...variants.map((v) => (Array.isArray(v.attrs) ? v.attrs.length : 0)));
    if (minCols < 2) return -1;

    const sizeRe = /\d+\s*[\*x×]\s*\d+|\d+\s*(?:cm|mm|m|kg|g|ml|l|pcs|个|件|套|双|支|片|包|盒)\b|^(?:xxs|xs|s|m|l|xl|2xl|3xl|4xl|5xl)$/i;
    let bestDim = -1;
    let bestScore = -1;

    for (let col = 0; col < minCols; col++) {
      const groups = new Map();
      let sizeHits = 0;
      for (const v of variants) {
        const key = String(v.attrs[col] || "").trim();
        if (!key) continue;
        if (sizeRe.test(key)) sizeHits++;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(v);
      }
      const gCount = groups.size;
      if (gCount < 1 || gCount >= variants.length) continue;

      // Higher score if all items within each group share identical 1688 cost (e.g. Color varies, Size drives cost & weight)
      let uniformCostGroups = 0;
      let distinctGroupCosts = new Set();
      for (const list of groups.values()) {
        const costs = new Set(list.map((x) => Number(x.cost_cny || 0).toFixed(2)));
        if (costs.size === 1) uniformCostGroups++;
        for (const c of costs) distinctGroupCosts.add(c);
      }
      const attrName = String(variants[0]?.attr_names?.[col] || "").toLowerCase();
      const nameBonus = /size|尺码|尺寸|规格|重量|weight|数量|套装|pack/.test(attrName) ? 30 : 0;
      const colorPenalty = /color|colour|颜色/.test(attrName) ? -25 : 0;
      const sizeBonus = (sizeHits / variants.length) * 40;
      const costAlignBonus = (uniformCostGroups / gCount) * 35 + (distinctGroupCosts.size > 1 ? 15 : 0);
      const score = nameBonus + colorPenalty + sizeBonus + costAlignBonus;
      if (score > bestScore) {
        bestScore = score;
        bestDim = col;
      }
    }
    return bestDim;
  }

  function buildConfirmDisplayGroups() {
    const { rows, groupDim, grouped } = confirmModalState;
    if (!grouped || groupDim < 0) {
      return rows.map((r, idx) => {
        const attrsText = Array.isArray(r.attrs) && r.attrs.length ? r.attrs.join(" / ") : "";
        return {
          key: `row:${idx}`,
          title: attrsText || r.sku || `规格 #${idx + 1}`,
          sub: r.sku || "",
          indices: [idx],
        };
      });
    }
    const map = new Map();
    rows.forEach((r, idx) => {
      const k = String((r.attrs && r.attrs[groupDim]) || r.sku || `#${idx + 1}`);
      if (!map.has(k)) {
        map.set(k, { key: `grp:${k}`, title: k, indices: [], others: new Set() });
      }
      const g = map.get(k);
      g.indices.push(idx);
      if (Array.isArray(r.attrs)) {
        r.attrs.forEach((a, ci) => {
          if (ci !== groupDim && a) g.others.add(a);
        });
      }
    });
    return Array.from(map.values()).map((g) => {
      const othersArr = Array.from(g.others);
      const sub = othersArr.length > 0
        ? `含 ${g.indices.length} 个规格 (${othersArr.slice(0, 4).join("、")}${othersArr.length > 4 ? "等" : ""})`
        : `含 ${g.indices.length} 个规格`;
      return { key: g.key, title: g.title, sub, indices: g.indices };
    });
  }

  function updateConfirmSummary() {
    if (!els.confirmSummary) return;
    const rows = confirmModalState.rows;
    const validUsd = rows.map((r) => parseFloat(r.quote_usd)).filter((x) => Number.isFinite(x) && x > 0);
    const validW = rows.map((r) => parseFloat(r.weight_g)).filter((x) => Number.isFinite(x) && x > 0);
    const parts = [`共 ${rows.length} 个规格`];
    if (validUsd.length > 0) {
      const mn = Math.min(...validUsd);
      const mx = Math.max(...validUsd);
      parts.push(mn === mx ? `售价 $${mn.toFixed(2)}` : `售价 $${mn.toFixed(2)}~$${mx.toFixed(2)}`);
    }
    if (validW.length > 0) {
      const mnW = Math.min(...validW);
      const mxW = Math.max(...validW);
      parts.push(mnW === mxW ? `${mnW}g` : `${mnW}~${mxW}g`);
    }
    const missingCount = rows.filter((r) => !(parseFloat(r.weight_g) > 0) || !(parseFloat(r.quote_usd) > 0)).length;
    if (missingCount > 0) {
      parts.push(`待补齐 ${missingCount} 项`);
    }
    els.confirmSummary.textContent = parts.join(" · ");
  }

  async function recalcConfirmRows(targetIndices) {
    const task = confirmModalState.task;
    if (!task) return;
    const rows = confirmModalState.rows;
    const expressFee = Number(task.domestic_shipping_cny || 0);
    const seq = ++confirmModalState.calcSeq;

    const toCalc = [];
    for (const idx of targetIndices) {
      const r = rows[idx];
      if (!r || r.manual_price) continue;
      const c = parseFloat(r.cost_cny);
      const w = parseFloat(r.weight_g);
      if (!Number.isFinite(c) || c < 0 || !Number.isFinite(w) || w <= 0) {
        r.quote_usd = "";
        r.overweight = false;
        r.calc_error = "";
        continue;
      }
      toCalc.push({ idx, cost_cny: Number((c + expressFee).toFixed(2)), weight_g: w });
    }

    if (toCalc.length > 0) {
      try {
        const res = await fetch("/api/quote/calculate-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json; charset=utf-8" },
          body: JSON.stringify({
            items: toCalc.map((x) => ({ cost_cny: x.cost_cny, weight_g: x.weight_g })),
            exchange_rate: Number(task.exchange_rate || 6.66),
            margin_pct: Number(task.margin_pct ?? 20),
            country: task.country || "巴西",
            preference: task.preference || "Aliexpress 普货",
          }),
        });
        if (seq !== confirmModalState.calcSeq) return;
        if (res.ok) {
          const data = await res.json();
          const results = Array.isArray(data.results) ? data.results : [];
          toCalc.forEach((item, pos) => {
            const r = rows[item.idx];
            if (!r || r.manual_price) return;
            const out = results[pos];
            if (out && out.ok) {
              r.quote_usd = Number(out.quote_usd).toFixed(2);
              r.freight_cny = out.freight_cny;
              r.overweight = false;
              r.calc_error = "";
            } else {
              r.quote_usd = "";
              r.overweight = Boolean(out?.overweight);
              r.calc_error = out?.error || "计算失败";
            }
          });
        }
      } catch {
        // Keep previous state on transient fetch glitch
      }
    }
    syncConfirmRowDomValues();
    updateConfirmSummary();
  }

  function scheduleRecalcConfirm(indices) {
    clearTimeout(confirmModalState.calcTimer);
    confirmModalState.calcTimer = setTimeout(() => {
      recalcConfirmRows(indices);
    }, 150);
  }

  function syncConfirmRowDomValues() {
    if (!els.confirmTbody) return;
    const groups = buildConfirmDisplayGroups();
    const trs = Array.from(els.confirmTbody.querySelectorAll("tr"));
    groups.forEach((g, gIdx) => {
      const tr = trs[gIdx];
      if (!tr) return;
      const rep = confirmModalState.rows[g.indices[0]];
      if (!rep) return;
      const pInp = tr.querySelector('input[data-col="price"]');
      const metaLine = tr.querySelector(".cv-meta-line");
      if (pInp && document.activeElement !== pInp) {
        pInp.value = rep.quote_usd !== "" && rep.quote_usd != null ? String(rep.quote_usd) : "";
      }
      if (pInp) {
        pInp.classList.toggle("is-missing", !(parseFloat(rep.quote_usd) > 0));
      }
      if (metaLine) {
        renderConfirmPriceMeta(metaLine, g, rep);
      }
    });
  }

  function renderConfirmPriceMeta(metaLine, group, rep) {
    metaLine.replaceChildren();
    if (rep.manual_price) {
      metaLine.appendChild(el("span", "cv-tag-manual", "已手改"));
      const resetBtn = el("button", "cv-reset-btn", "恢复自动");
      resetBtn.type = "button";
      resetBtn.addEventListener("click", () => {
        for (const i of group.indices) {
          confirmModalState.rows[i].manual_price = false;
        }
        recalcConfirmRows(group.indices);
      });
      metaLine.appendChild(resetBtn);
    } else if (rep.overweight) {
      metaLine.appendChild(el("span", "cv-tag-warn", `超${state.maxWeightG}g，请直接手填$`));
    } else if (rep.calc_error) {
      metaLine.appendChild(el("span", "cv-tag-warn", rep.calc_error));
    } else if (rep.freight_cny != null && parseFloat(rep.quote_usd) > 0) {
      metaLine.appendChild(document.createTextNode(`自动算价 · 运费¥${Number(rep.freight_cny).toFixed(2)}`));
    } else {
      metaLine.appendChild(document.createTextNode("填重量后自动计算，也可直接改"));
    }
  }

  function renderConfirmVariantsTable() {
    if (!els.confirmTbody) return;
    const groups = buildConfirmDisplayGroups();
    const frag = document.createDocumentFragment();

    for (const g of groups) {
      const rep = confirmModalState.rows[g.indices[0]];
      const tr = document.createElement("tr");

      // Col 1: Spec / SKU
      const tdSpec = el("td");
      tdSpec.appendChild(el("span", "cv-spec-title", g.title));
      if (g.sub) tdSpec.appendChild(el("span", "cv-spec-sub mono", g.sub));
      tr.appendChild(tdSpec);

      // Col 2: 1688 Purchase Cost (CNY) - Left Input
      const tdCost = el("td");
      const costInp = document.createElement("input");
      costInp.type = "text";
      costInp.inputMode = "decimal";
      costInp.className = "cv-input";
      costInp.dataset.col = "cost";
      costInp.placeholder = "进货价";
      costInp.value = rep.cost_cny !== "" && rep.cost_cny != null ? String(rep.cost_cny) : "";
      costInp.addEventListener("input", () => {
        const val = costInp.value.trim();
        for (const i of g.indices) {
          confirmModalState.rows[i].cost_cny = val;
        }
        costInp.classList.toggle("is-missing", val === "" || !(parseFloat(val) >= 0));
        scheduleRecalcConfirm(g.indices);
      });
      tdCost.appendChild(costInp);
      tr.appendChild(tdCost);

      // Col 3: Weight (g) - Left Input
      const tdWeight = el("td");
      const wInp = document.createElement("input");
      wInp.type = "text";
      wInp.inputMode = "decimal";
      wInp.className = "cv-input";
      wInp.dataset.col = "weight";
      wInp.placeholder = "填克重(g)";
      wInp.value = rep.weight_g !== "" && rep.weight_g != null ? String(rep.weight_g) : "";
      wInp.classList.toggle("is-missing", !(parseFloat(wInp.value) > 0));
      wInp.addEventListener("input", () => {
        const val = wInp.value.trim();
        for (const i of g.indices) {
          confirmModalState.rows[i].weight_g = val;
        }
        wInp.classList.toggle("is-missing", !(parseFloat(val) > 0));
        scheduleRecalcConfirm(g.indices);
      });
      tdWeight.appendChild(wInp);
      tr.appendChild(tdWeight);

      // Col 4: AK Price ($) - Right Live Quote + Direct Manual Override
      const tdPrice = el("td");
      const pWrap = el("div", "cv-price-cell");
      const pRow = el("div", "cv-price-row");
      const pInp = document.createElement("input");
      pInp.type = "text";
      pInp.inputMode = "decimal";
      pInp.className = "cv-input";
      pInp.dataset.col = "price";
      pInp.placeholder = "美元售价";
      pInp.value = rep.quote_usd !== "" && rep.quote_usd != null ? String(rep.quote_usd) : "";
      pInp.classList.toggle("is-missing", !(parseFloat(pInp.value) > 0));
      const metaLine = el("div", "cv-meta-line");
      renderConfirmPriceMeta(metaLine, g, rep);
      pInp.addEventListener("input", () => {
        const val = pInp.value.trim();
        for (const i of g.indices) {
          confirmModalState.rows[i].quote_usd = val;
          confirmModalState.rows[i].manual_price = true;
          confirmModalState.rows[i].overweight = false;
          confirmModalState.rows[i].calc_error = "";
        }
        pInp.classList.toggle("is-missing", !(parseFloat(val) > 0));
        renderConfirmPriceMeta(metaLine, g, confirmModalState.rows[g.indices[0]]);
        updateConfirmSummary();
      });
      pRow.appendChild(pInp);
      pWrap.appendChild(pRow);
      pWrap.appendChild(metaLine);
      tdPrice.appendChild(pWrap);
      tr.appendChild(tdPrice);

      frag.appendChild(tr);
    }

    els.confirmTbody.replaceChildren(frag);
    updateConfirmSummary();
  }

  async function openConfirmVariantsModal(task) {
    if (!els.confirmDialog || !task) return;
    clearAlert(els.confirmFeedback);
    const srcVariants = Array.isArray(task.result?.pending_variants) && task.result.pending_variants.length
      ? task.result.pending_variants
      : (Array.isArray(task.result?.variant_quotes) ? task.result.variant_quotes : []);

    confirmModalState.task = task;
    confirmModalState.rows = srcVariants.map((v) => ({
      sku: String(v.sku || "").trim(),
      attrs: Array.isArray(v.attrs) ? v.attrs.slice() : [],
      attr_names: Array.isArray(v.attr_names) ? v.attr_names.slice() : [],
      cost_cny: v.cost_cny != null ? String(v.cost_cny) : "",
      weight_g: v.weight_g != null && Number(v.weight_g) > 0 ? String(v.weight_g) : "",
      quote_usd: v.quote_usd != null && Number(v.quote_usd) > 0 ? Number(v.quote_usd).toFixed(2) : "",
      manual_price: Boolean(v.manual_price),
      freight_cny: v.freight_cny ?? null,
      overweight: false,
      calc_error: "",
    }));
    confirmModalState.groupDim = detectWeightGroupDim(confirmModalState.rows);
    confirmModalState.grouped = confirmModalState.groupDim >= 0;

    els.confirmTitle.textContent = `确认各规格重量与价格 · ${task.task_id}`;
    els.confirmHero.replaceChildren();
    const hero = el("div", "detail-product-hero");
    const heroThumb = taskThumbPath(task);
    if (heroThumb) {
      const img = el("img", "detail-hero-img");
      img.src = heroThumb;
      img.alt = task.product_title || task.translated_title || task.task_id;
      hero.appendChild(img);
    }
    const meta = el("div", "detail-hero-meta");
    meta.appendChild(el("p", "detail-hero-title", task.product_title || task.translated_title || task.main_sku || task.task_id));
    const feeVal = Number(task.domestic_shipping_cny || 0);
    const subBits = [
      task.main_sku ? `SKU: ${task.main_sku}` : "",
      `国内快递 +¥${feeVal}`,
      `利润率 ${task.margin_pct ?? 20}%`,
      `线路 ${task.preference || "Aliexpress 普货"}`,
    ].filter(Boolean);
    meta.appendChild(el("p", "detail-hero-sub mono", subBits.join(" · ")));
    hero.appendChild(meta);
    els.confirmHero.appendChild(hero);

    if (els.confirmGroupWrap && els.confirmGroupToggle && els.confirmGroupLabel) {
      if (confirmModalState.groupDim >= 0) {
        const groups = buildConfirmDisplayGroups();
        const dimName = confirmModalState.rows[0]?.attr_names?.[confirmModalState.groupDim] || "尺寸/规格";
        els.confirmGroupWrap.hidden = false;
        els.confirmGroupToggle.checked = true;
        els.confirmGroupLabel.textContent = `按「${dimName}」智能分组（${confirmModalState.rows.length} 个 SKU → ${groups.length} 行）`;
      } else {
        els.confirmGroupWrap.hidden = true;
        els.confirmGroupToggle.checked = false;
      }
    }

    renderConfirmVariantsTable();
    els.confirmDialog.showModal();

    // Immediately calculate quotes for all variants that already have a prefilled weight from Mabang
    const allIndices = confirmModalState.rows.map((_, i) => i);
    await recalcConfirmRows(allIndices);
  }

  async function submitConfirmedVariants() {
    const task = confirmModalState.task;
    if (!task) return;
    clearAlert(els.confirmFeedback);
    const rows = confirmModalState.rows;
    const payloadVariants = [];
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      const label = (r.attrs && r.attrs.length ? r.attrs.join(" / ") : r.sku) || `第 ${i + 1} 行`;
      const costNum = parseFloat(r.cost_cny);
      const weightNum = parseFloat(r.weight_g);
      const priceNum = parseFloat(r.quote_usd);
      if (!Number.isFinite(costNum) || costNum < 0) {
        showAlert(els.confirmFeedback, "error", `${label} 缺少有效的 1688 进货价`);
        return;
      }
      if (!Number.isFinite(weightNum) || weightNum <= 0) {
        showAlert(els.confirmFeedback, "error", `${label} 请填写大于 0 的重量(g)`);
        return;
      }
      if (!Number.isFinite(priceNum) || priceNum <= 0) {
        showAlert(
          els.confirmFeedback,
          "error",
          weightNum > state.maxWeightG
            ? `${label} 重量超过 ${state.maxWeightG}g，请在右侧直接手填 AK 售价($)`
            : `${label} 缺少有效的 AK 售价($)`
        );
        return;
      }
      payloadVariants.push({
        sku: r.sku,
        attrs: r.attrs,
        attr_names: r.attr_names,
        cost_cny: Number(costNum.toFixed(2)),
        weight_g: Number(weightNum.toFixed(2)),
        quote_usd: Number(priceNum.toFixed(2)),
        manual_price: Boolean(r.manual_price),
      });
    }

    els.btnConfirmSubmit.disabled = true;
    const origTxt = els.btnConfirmSubmit.textContent;
    els.btnConfirmSubmit.textContent = "提交中...";
    try {
      const res = await fetch(`/api/tasks/${encodeURIComponent(task.task_id)}/confirm-variants`, {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({ variants: payloadVariants }),
      });
      const data = await res.json();
      if (!res.ok) {
        showAlert(els.confirmFeedback, "error", data.error || "提交失败");
        return;
      }
      if (data.task) upsertTask(data.task);
      els.confirmDialog.close();
      showToast("已确认重价，开始上架 AK", `任务 ${task.task_id}（跳过马帮，按 ${payloadVariants.length} 个规格写入价格与重量）`, "success");
      await fetchTasks();
    } catch (err) {
      showAlert(els.confirmFeedback, "error", `提交失败: ${err.message}`);
    } finally {
      els.btnConfirmSubmit.disabled = false;
      els.btnConfirmSubmit.textContent = origTxt;
    }
  }

  async function cancelTask(taskId, btn) {
    if (btn) {
      btn.disabled = true;
      btn.textContent = "取消中...";
    }
    try {
      const res = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, {
        method: "POST",
      });
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (data.task) upsertTask(data.task);
        showToast("已取消采集", `任务 ${taskId} 已停止`, "info");
        await fetchTasks();
      } else {
        const d = await res.json().catch(() => ({}));
        showToast("取消失败", d.error || "无法取消该任务", "error");
        if (btn) {
          btn.disabled = false;
          btn.textContent = "取消";
        }
      }
    } catch (err) {
      showToast("取消请求失败", err.message, "error");
      if (btn) {
        btn.disabled = false;
        btn.textContent = "取消";
      }
    }
  }

  async function retryTask(taskId) {
    try {
      const res = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/retry`, {
        method: "POST",
      });
      if (res.ok) {
        showToast("已重新提交", `任务 ${taskId} 已重新排队`, "info");
        await fetchTasks();
      } else {
        const d = await res.json().catch(() => ({}));
        showToast("无法重试", d.error || "重试失败", "error");
      }
    } catch (err) {
      showToast("重试请求失败", err.message, "error");
    }
  }

  async function setTaskArchived(taskId, archived) {
    try {
      const action = archived ? "archive" : "unarchive";
      const res = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/${action}`, {
        method: "POST",
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        if (data.task) upsertTask(data.task);
        else await fetchTasks();
        showToast(archived ? "已归档任务" : "已还原任务", taskId, "info");
      } else {
        showToast(archived ? "归档失败" : "还原失败", data.error || "操作失败", "error");
      }
    } catch (err) {
      showToast(archived ? "归档请求失败" : "还原请求失败", err.message, "error");
    }
  }

  async function archiveCompletedInScope() {
    const of = state.ownerFilter;
    const clientName = of === "__MINE__" ? getCurrentDeviceName() : (of !== "ALL" ? of : "");
    try {
      const res = await fetch("/api/tasks/archive-batch", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: JSON.stringify({
          statuses: ["SUCCESS"],
          client_name: clientName || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        await fetchTasks();
        showToast("批量归档完成", `已归档 ${data.archived_count || 0} 条已上架任务`, "success");
      } else {
        showToast("批量归档失败", data.error || "操作失败", "error");
      }
    } catch (err) {
      showToast("批量归档请求失败", err.message, "error");
    }
  }

  async function deleteTask(taskId) {
    try {
      const res = await fetch(`/api/tasks/${encodeURIComponent(taskId)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        state.tasks = state.tasks.filter((x) => x.task_id !== taskId);
        renderTasks();
        showToast("已删除任务", taskId, "info");
      } else {
        const d = await res.json().catch(() => ({}));
        showToast("删除失败", d.error || "无法删除该任务", "error");
      }
    } catch (err) {
      showToast("删除请求失败", err.message, "error");
    }
  }

  async function fetchTasks() {
    try {
      const res = await fetch("/api/tasks?limit=500");
      if (!res.ok) return;
      const tasks = await res.json();
      state.tasks = Array.isArray(tasks) ? tasks : [];
      renderTasks();
    } catch {
      // Ignore transient poll errors
    }
  }

  function upsertTask(task) {
    if (!task || !task.task_id) return;
    const idx = state.tasks.findIndex((x) => x.task_id === task.task_id);
    if (idx >= 0) {
      state.tasks[idx] = task;
    } else {
      state.tasks.unshift(task);
    }
    renderTasks();
  }

  function connectSSE() {
    if (state.eventSource) {
      state.eventSource.close();
    }
    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onopen = () => {
      els.ssePill.dataset.state = "connected";
      els.sseStatusText.textContent = "已连接";
    };

    es.onerror = () => {
      els.ssePill.dataset.state = "error";
      els.sseStatusText.textContent = "重连中...";
    };

    es.addEventListener("task_update", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.event === "deleted" && payload.task?.task_id) {
          state.tasks = state.tasks.filter((x) => x.task_id !== payload.task.task_id);
          renderTasks();
          return;
        }
        upsertTask(payload.task);
        if (payload.event === "waiting_confirm" && payload.task) {
          showToast(
            `任务 ${payload.task.task_id} 待确认重价`,
            `马帮已完成，点击「确认重价」填各规格重量后自动上架 AK`,
            "info"
          );
        } else if (payload.event === "completed" && payload.task) {
          const url = payload.task.ak_frontend_url || payload.task.ak_direct_url || "";
          showToast(
            `任务 ${payload.task.task_id} 已上架`,
            `SKU ${payload.task.main_sku || "-"} · ${url}`,
            "success"
          );
        } else if (payload.event === "failed" && payload.task) {
          showToast(
            `任务 ${payload.task.task_id} 异常`,
            payload.task.error || "执行异常",
            "error"
          );
        } else if (payload.event === "cancelled" && payload.task) {
          showToast(
            `任务 ${payload.task.task_id} 已取消`,
            "需要时可点击重试重新采集",
            "info"
          );
        }
      } catch {}
    });
  }

  function bindEvents() {
    els.tabManual.addEventListener("click", () => switchTab("manual"));
    els.tabUpload.addEventListener("click", () => switchTab("upload"));
    [els.tabManual, els.tabUpload].forEach((tabBtn) => {
      tabBtn.addEventListener("keydown", (e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          const nextMode = tabBtn === els.tabManual ? "upload" : "manual";
          switchTab(nextMode);
          (nextMode === "manual" ? els.tabManual : els.tabUpload).focus();
        }
      });
    });

    if (els.toolsPopover) {
      els.toolsPopover.addEventListener("click", (e) => {
        if (e.target.closest("a.popover-item")) {
          hideToolsPopover();
        }
      });
    }
    if (els.btnCopyLanUrl) {
      els.btnCopyLanUrl.addEventListener("click", () => {
        hideToolsPopover();
        copyText(state.primaryLanUrl);
      });
    }

    if (els.btnDownloadPreviewXlsx) {
      els.btnDownloadPreviewXlsx.addEventListener("click", downloadPreviewXlsx);
    }

    els.manualForm.querySelectorAll('input[name="quote_mode"]').forEach((r) => {
      r.addEventListener("change", updateQuoteModeVisibility);
    });
    els.manualForm.querySelectorAll('input[name="express_fee"]').forEach((r) => {
      r.addEventListener("change", refreshLiveQuote);
    });

    [
      els.costCny,
      els.weightVal,
      els.weightUnit,
      els.marginPct,
      els.exchangeRate,
      els.countrySelect,
      els.channelPref,
    ].forEach((inputEl) => {
      inputEl.addEventListener("input", scheduleQuotePreview);
      inputEl.addEventListener("change", scheduleQuotePreview);
    });

    [
      els.shippingTemplate,
      els.akCategory,
      els.marginPct,
      els.uploadShippingTemplate,
      els.uploadCategory,
    ].forEach((elItem) => {
      if (!elItem) return;
      elItem.addEventListener("input", updateSummaryBadges);
      elItem.addEventListener("change", updateSummaryBadges);
    });

    if (els.deviceNameInput) {
      els.deviceNameInput.addEventListener("input", () => {
        if (els.deviceNameInput.value.trim()) {
          persistClientName(els.deviceNameInput.value, true);
        }
      });
      els.deviceNameInput.addEventListener("change", () => {
        const val = els.deviceNameInput.value.trim() || "Win-Workstation";
        els.deviceNameInput.value = val;
        persistClientName(val, true);
      });
    }
    els.clientName.addEventListener("change", () => persistClientName(els.clientName.value, true));
    els.uploadClientName.addEventListener("change", () => persistClientName(els.uploadClientName.value, true));
    if (els.ownerFilter) {
      els.ownerFilter.addEventListener("change", () => {
        state.ownerFilter = els.ownerFilter.value || "ALL";
        renderTasks();
      });
    }

    if (els.confirmGroupToggle) {
      els.confirmGroupToggle.addEventListener("change", () => {
        confirmModalState.grouped = Boolean(els.confirmGroupToggle.checked);
        renderConfirmVariantsTable();
      });
    }
    if (els.btnConfirmCancel) {
      els.btnConfirmCancel.addEventListener("click", () => {
        if (els.confirmDialog?.open) els.confirmDialog.close();
      });
    }
    if (els.btnConfirmSubmit) {
      els.btnConfirmSubmit.addEventListener("click", submitConfirmedVariants);
    }

    els.manualForm.addEventListener("submit", handleManualSubmit);
    els.btnParseFile.addEventListener("click", parseSelectedFile);
    els.uploadForm.addEventListener("submit", handleBatchUploadSubmit);

    els.uploadFileInput.addEventListener("change", () => {
      const f = els.uploadFileInput.files?.[0];
      state.parsedUploadItems = [];
      els.btnSubmitBatch.disabled = true;
      els.uploadPreviewArea.hidden = true;
      clearAlert(els.uploadFeedback);
      if (f) {
        els.dropzoneLabel.textContent = `已选: ${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB)`;
        els.uploadFileInput.setCustomValidity("");
      } else {
        els.dropzoneLabel.textContent = "选择或拖入报价表";
      }
    });

    ["dragenter", "dragover"].forEach((evt) => {
      els.fileDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.fileDropzone.classList.add("is-dragover");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      els.fileDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        els.fileDropzone.classList.remove("is-dragover");
      });
    });
    els.fileDropzone.addEventListener("drop", (e) => {
      if (e.dataTransfer?.files?.length) {
        els.uploadFileInput.files = e.dataTransfer.files;
        els.uploadFileInput.dispatchEvent(new Event("change", { bubbles: true }));
      }
    });

    if (els.btnArchiveCompleted) {
      let archTimer = null;
      els.btnArchiveCompleted.addEventListener("click", () => {
        const btn = els.btnArchiveCompleted;
        if (btn.dataset.armed === "1") {
          clearTimeout(archTimer);
          btn.dataset.armed = "0";
          btn.className = "btn btn-secondary btn-xs";
          archiveCompletedInScope();
          return;
        }
        btn.dataset.armed = "1";
        btn.className = "btn btn-primary btn-xs";
        renderTasks();
        archTimer = setTimeout(() => {
          btn.dataset.armed = "0";
          btn.className = "btn btn-secondary btn-xs";
          renderTasks();
        }, 3000);
      });
    }

    els.statusFilterBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.statusFilter = btn.dataset.status || "ALL";
        els.statusFilterBtns.forEach((b) => b.classList.toggle("is-active", b === btn));
        renderTasks();
      });
    });

    els.filterForm.addEventListener("submit", (e) => e.preventDefault());
    els.searchInput.addEventListener("input", () => {
      state.filterQuery = els.searchInput.value;
      renderTasks();
    });
    els.searchInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
      }
    });
  }

  async function init() {
    restoreSavedClientName();
    setupValidationSync();
    setupDialog();
    bindEvents();
    updateQuoteModeVisibility();
    updateSummaryBadges();
    await loadServerInfoAndConfig();
    await refreshLiveQuote();
    await fetchTasks();
    connectSSE();
    setInterval(fetchTasks, 5000);
  }

  init();
})();
