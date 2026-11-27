(() => {
  "use strict";

  const state = {
    tasks: [],
    parsedUploadItems: [],
    latestQuoteCalc: null,
    calcTimer: null,
    eventSource: null,
    filterQuery: "",
    maxWeightG: 2000,
    toastSeq: 0,
    pendingToasts: [],
  };

  const els = {
    ssePill: document.getElementById("sse-pill"),
    sseStatusText: document.getElementById("sse-status-text"),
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
    directQuoteSection: document.getElementById("direct-quote-section"),
    costCny: document.getElementById("cost-cny"),
    weightVal: document.getElementById("weight-val"),
    weightUnit: document.getElementById("weight-unit"),
    weightHint: document.getElementById("weight-hint"),
    marginPct: document.getElementById("margin-pct"),
    exchangeRate: document.getElementById("exchange-rate"),
    countrySelect: document.getElementById("country-select"),
    channelPref: document.getElementById("channel-pref"),
    directPrice: document.getElementById("direct-price"),
    shippingTemplate: document.getElementById("shipping-template"),
    akCategory: document.getElementById("ak-category"),
    taskNote: document.getElementById("task-note"),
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
    btnParseFile: document.getElementById("btn-parse-file"),
    btnSubmitBatch: document.getElementById("btn-submit-batch"),
    uploadPreviewArea: document.getElementById("upload-preview-area"),
    parsedCount: document.getElementById("parsed-count"),
    uploadPreviewBody: document.getElementById("upload-preview-body"),
    uploadFeedback: document.getElementById("upload-feedback"),
    queueStatsSummary: document.getElementById("queue-stats-summary"),
    filterForm: document.getElementById("filter-form"),
    searchInput: document.getElementById("search-input"),
    tasksTbody: document.getElementById("tasks-tbody"),
    detailDialog: document.getElementById("detail-dialog"),
    detailTitle: document.getElementById("detail-title"),
    detailBody: document.getElementById("detail-body"),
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

  // Accessible validation sync following validate-input-after-interaction guidance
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

  // Native Dialog light-dismiss fallback + returnValue reset + flush deferred toasts
  function setupDialog() {
    const dialog = els.detailDialog;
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
      if (state.pendingToasts.length > 0) {
        const queued = state.pendingToasts.splice(0);
        for (const item of queued) {
          showToast(item.title, item.message, item.tone);
        }
      }
    });
  }

  function repositionToasts() {
    const items = Array.from(els.toastRegion.querySelectorAll(".toast-item"));
    let offset = 0;
    for (let i = items.length - 1; i >= 0; i--) {
      const node = items[i];
      node.style.setProperty("--toast-offset", `${offset}px`);
      offset += (node.offsetHeight || 64) + 8;
    }
  }

  // Popover-based persistent toast notifications positioned safely in Top Layer
  function showToast(title, message, tone = "info") {
    if (els.detailDialog && els.detailDialog.open) {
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

    const closeBtn = el("button", "btn btn-secondary btn-sm", "关闭");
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
      try {
        document.ariaNotify(`${title}: ${message}`);
      } catch {}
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
      }, 6500);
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

  // Tabs switching
  function switchTab(mode) {
    const isManual = mode === "manual";
    els.tabManual.classList.toggle("is-active", isManual);
    els.tabUpload.classList.toggle("is-active", !isManual);
    els.tabManual.setAttribute("aria-selected", isManual ? "true" : "false");
    els.tabUpload.setAttribute("aria-selected", !isManual ? "true" : "false");
    els.panelManual.hidden = !isManual;
    els.panelUpload.hidden = isManual;
  }

  function updateQuoteModeVisibility() {
    const selected = els.manualForm.querySelector('input[name="quote_mode"]:checked')?.value || "auto";
    const isAuto = selected === "auto";
    els.autoCalcSection.hidden = !isAuto;
    els.directQuoteSection.hidden = isAuto;
    els.costCny.required = isAuto;
    els.weightVal.required = isAuto;
    els.directPrice.required = !isAuto;
    els.autoCalcSection.querySelectorAll("input, select").forEach((ctrl) => {
      ctrl.disabled = !isAuto;
    });
    els.directQuoteSection.querySelectorAll("input, select").forEach((ctrl) => {
      ctrl.disabled = isAuto;
    });
  }

  function updateWeightHint() {
    const val = parseFloat(els.weightVal.value);
    const unit = els.weightUnit.value;
    if (!Number.isFinite(val) || val <= 0) {
      els.weightHint.textContent = "支持克 (g) 或千克 (kg)，自动换算";
      return;
    }
    if (unit === "g") {
      els.weightHint.textContent = `当前输入 ${val} 克 = ${(val / 1000).toFixed(4)} kg（对应报价表 E3）`;
    } else {
      els.weightHint.textContent = `当前输入 ${val} kg = ${(val * 1000).toFixed(1)} 克`;
    }
  }

  async function refreshLiveQuote() {
    updateWeightHint();
    const cost = parseFloat(els.costCny.value);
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
      els.previewQuoteUsd.textContent = `$${Number(rec.quote_usd).toFixed(2)}`;
      els.previewChannel.textContent = `${rec.channel} (${rec.logistics_attr})`;
      els.previewProfit.textContent = `¥${Number(rec.freight_cny).toFixed(2)} / ¥${Number(rec.profit_cny).toFixed(2)}`;

      const frag = document.createDocumentFragment();
      for (const ch of data.channels) {
        const tr = document.createElement("tr");
        if (ch.channel === rec.channel && ch.logistics_attr === rec.logistics_attr) {
          tr.className = "is-selected";
        }
        tr.appendChild(el("td", "", ch.channel));
        tr.appendChild(el("td", "", ch.logistics_attr));
        tr.appendChild(el("td", "mono", Number(ch.freight_cny).toFixed(2)));
        tr.appendChild(el("td", "mono", Number(ch.quote_usd).toFixed(2)));
        tr.appendChild(el("td", "mono", Number(ch.profit_cny).toFixed(2)));
        frag.appendChild(tr);
      }
      els.previewChannelsBody.replaceChildren(frag);
    } catch {
      // Transient network errors handled silently during typing preview
    }
  }

  function scheduleQuotePreview() {
    clearTimeout(state.calcTimer);
    state.calcTimer = setTimeout(refreshLiveQuote, 160);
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
        els.macEndpointInfo.textContent = `Mac 局域网地址：${primaryUrl} · 模板：${info.template_name}`;
        els.footerLanUrl.textContent = `Mac Hub: ${primaryUrl}`;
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
            while (sel.options.length > 4) {
              sel.remove(4);
            }
            for (const ch of cfg.channels) {
              const opt = el("option", "", `指定线路: ${ch}`);
              opt.value = `线路:${ch}`;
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
      els.manualForm.reportValidity();
      const firstInvalid = els.manualForm.querySelector(":invalid");
      if (firstInvalid) firstInvalid.focus();
      return;
    }

    const mode = els.manualForm.querySelector('input[name="quote_mode"]:checked')?.value || "auto";
    const clientName = els.clientName.value.trim() || "Win-Workstation";
    const shippingTpl = els.shippingTemplate.value.trim() || "普货 包邮";
    const category = els.akCategory.value.trim() || "自动判断";
    const note = els.taskNote.value.trim();

    const items = urls.map((url) => {
      if (mode === "direct") {
        return {
          url,
          quote_usd: parseFloat(els.directPrice.value),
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
        exchange_rate: parseFloat(els.exchangeRate.value || "6.8"),
        country: els.countrySelect.value,
        preference: els.channelPref.value,
        shipping_template: shippingTpl,
        category,
        note,
      };
    });

    els.btnSubmitManual.disabled = true;
    const oldText = els.btnSubmitManual.textContent;
    els.btnSubmitManual.textContent = "正在同步到 Mac...";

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
      showAlert(els.manualFeedback, "success", `已同步 ${count} 个任务到 Mac 队列（首个编号 ${firstId}），处理完成后将自动回传 AK 链接。`);
      els.sourceUrls.value = "";
      await fetchTasks();
    } catch (err) {
      showAlert(els.manualFeedback, "error", `连接 Mac 节点失败: ${err.message}`);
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
    const rate = parseFloat(els.exchangeRate.value || "6.8");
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
          urlCell.appendChild(el("span", "sub-meta", "缺少链接（请在上方填入补充采集地址）"));
        }
        tr.appendChild(urlCell);

        const cwText = it.cost_cny != null && it.weight_g != null ? `¥${it.cost_cny} / ${it.weight_g}g` : "直接报价";
        tr.appendChild(el("td", "mono", cwText));
        tr.appendChild(el("td", "mono", `$${Number(it.quote_usd).toFixed(2)}`));
        tr.appendChild(el("td", "", `${it.channel || "-"} (${it.logistics_attr || "-"})`));
        frag.appendChild(tr);
      }
      els.uploadPreviewBody.replaceChildren(frag);
      els.uploadPreviewArea.hidden = false;

      const warnSuffix = Array.isArray(data.warnings) && data.warnings.length ? `（提示: ${data.warnings.join("；")}）` : "";
      if (missingUrlCount > 0) {
        els.btnSubmitBatch.disabled = true;
        showAlert(els.uploadFeedback, "info", `已解析 ${state.parsedUploadItems.length} 条报价，但有 ${missingUrlCount} 条缺少采集地址，请补充后重新点击解析。${warnSuffix}`);
      } else {
        els.btnSubmitBatch.disabled = state.parsedUploadItems.length === 0;
        showAlert(els.uploadFeedback, "success", `文件 ${data.filename} 解析成功，共 ${state.parsedUploadItems.length} 条任务可立即同步到 Mac。${warnSuffix}`);
      }
    } catch (err) {
      state.parsedUploadItems = [];
      els.btnSubmitBatch.disabled = true;
      els.uploadPreviewArea.hidden = true;
      showAlert(els.uploadFeedback, "error", `解析请求失败: ${err.message}`);
    } finally {
      els.btnParseFile.disabled = false;
      els.btnParseFile.textContent = "解析并预览报价";
    }
  }

  async function handleBatchUploadSubmit(e) {
    e.preventDefault();
    if (!state.parsedUploadItems.length) return;
    els.btnSubmitBatch.disabled = true;
    const oldText = els.btnSubmitBatch.textContent;
    els.btnSubmitBatch.textContent = "同步提交中...";

    try {
      const clientName = els.uploadClientName.value.trim() || "Win-Workstation";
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

      showAlert(els.uploadFeedback, "success", `已批量同步 ${data.created?.length || 0} 条任务到 Mac 队列！`);
      state.parsedUploadItems = [];
      els.uploadPreviewArea.hidden = true;
      els.uploadFileInput.value = "";
      els.dropzoneLabel.textContent = "点击选择文件，或将报价表拖拽至此";
      await fetchTasks();
    } catch (err) {
      showAlert(els.uploadFeedback, "error", `批量同步失败: ${err.message}`);
      els.btnSubmitBatch.disabled = false;
    } finally {
      els.btnSubmitBatch.textContent = oldText;
    }
  }

  function statusLabel(status) {
    switch (status) {
      case "QUEUED": return "排队等待";
      case "PROCESSING": return "Mac 采集中";
      case "SUCCESS": return "已上架同步";
      case "FAILED": return "执行异常";
      default: return status || "-";
    }
  }

  function renderTasks() {
    const q = state.filterQuery.trim().toLowerCase();
    const filtered = q
      ? state.tasks.filter((t) => {
          const hay = [
            t.task_id,
            t.client_name,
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
        })
      : state.tasks;

    const total = state.tasks.length;
    const queued = state.tasks.filter((t) => t.status === "QUEUED").length;
    const processing = state.tasks.filter((t) => t.status === "PROCESSING").length;
    const success = state.tasks.filter((t) => t.status === "SUCCESS").length;
    const failed = state.tasks.filter((t) => t.status === "FAILED").length;
    els.queueStatsSummary.textContent = `总计 ${total} · 排队 ${queued} · 进行中 ${processing} · 已生成 AK 链接 ${success} · 失败 ${failed}`;

    if (filtered.length === 0) {
      const tr = document.createElement("tr");
      const td = el("td", "empty-cell", total === 0 ? "暂无任务，请在左侧提交采集地址与报价" : "没有匹配筛选条件的任务");
      td.colSpan = 7;
      tr.appendChild(td);
      els.tasksTbody.replaceChildren(tr);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const t of filtered) {
      const tr = document.createElement("tr");

      // Col 1 (row header): task_id + timestamp
      const th = el("th", "mono");
      th.scope = "row";
      th.appendChild(document.createTextNode(t.task_id || ""));
      th.appendChild(el("span", "sub-meta", t.updated_at || ""));
      tr.appendChild(th);

      // Col 2: URL + client
      const tdSrc = el("td");
      tdSrc.dataset.label = "来源 / 终端";
      const safeSrc = safeHttpUrl(t.url);
      if (safeSrc) {
        const a = el("a", "url-truncate", t.url);
        a.href = safeSrc;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        tdSrc.appendChild(a);
      } else {
        tdSrc.appendChild(el("span", "url-truncate", t.url || "-"));
      }
      tdSrc.appendChild(el("span", "sub-meta", `${t.platform || "other"} · ${t.client_name || "-"}`));
      tr.appendChild(tdSrc);

      // Col 3: Cost & Weight
      const tdCW = el("td", "mono");
      tdCW.dataset.label = "成本与克重";
      if (t.cost_cny != null && t.weight_g != null) {
        tdCW.appendChild(document.createTextNode(`¥${Number(t.cost_cny).toFixed(2)}`));
        tdCW.appendChild(el("span", "sub-meta", `${Number(t.weight_g).toFixed(0)}g (${Number(t.weight_kg || t.weight_g / 1000).toFixed(3)}kg)`));
      } else {
        tdCW.appendChild(document.createTextNode("直接报价"));
        tdCW.appendChild(el("span", "sub-meta", t.country || "巴西"));
      }
      tr.appendChild(tdCW);

      // Col 4: Quote & Channel
      const tdQuote = el("td", "mono");
      tdQuote.dataset.label = "报价 / 渠道";
      tdQuote.appendChild(document.createTextNode(`$${Number(t.quote_usd).toFixed(2)}`));
      const chDesc = t.channel ? `${t.channel} (${t.logistics_attr || ""})` : "人工报价";
      tdQuote.appendChild(el("span", "sub-meta", chDesc));
      tr.appendChild(tdQuote);

      // Col 5: Status & Stage
      const tdStatus = el("td");
      tdStatus.dataset.label = "当前进度";
      const badge = el("span", `status-badge status-${t.status}`, statusLabel(t.status));
      tdStatus.appendChild(badge);
      tdStatus.appendChild(el("span", "sub-meta", t.error ? t.error : (t.stage_message || "")));
      tr.appendChild(tdStatus);

      // Col 6: Main SKU + AK URL
      const tdAk = el("td");
      tdAk.dataset.label = "主SKU与AK链接";
      const akBox = el("div", "ak-link-box");
      akBox.appendChild(el("span", "mono", t.main_sku ? `SKU: ${t.main_sku}` : "等待生成 SKU"));
      const akUrl = safeHttpUrl(t.ak_frontend_url || t.ak_direct_url);
      const inlineBtns = el("div", "ak-actions-inline");
      if (akUrl) {
        const akAnchor = el("a", "url-truncate", akUrl);
        akAnchor.href = akUrl;
        akAnchor.target = "_blank";
        akAnchor.rel = "noopener noreferrer";
        akBox.appendChild(akAnchor);

        const copyBtn = el("button", "btn btn-secondary btn-sm", "复制 AK 链接");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => copyText(akUrl, copyBtn));
        inlineBtns.appendChild(copyBtn);
      }
      const dlQuote = el("a", "btn btn-secondary btn-sm", "下载报价单");
      dlQuote.href = `/api/tasks/${encodeURIComponent(t.task_id)}/quote.xlsx`;
      dlQuote.setAttribute("download", `报价单_${t.task_id}.xlsx`);
      inlineBtns.appendChild(dlQuote);
      akBox.appendChild(inlineBtns);
      tdAk.appendChild(akBox);
      tr.appendChild(tdAk);

      // Col 7: Actions
      const tdOps = el("td");
      tdOps.dataset.label = "操作";
      const opsWrap = el("div", "ak-actions-inline");
      const detailBtn = el("button", "btn btn-secondary btn-sm", "明细");
      detailBtn.type = "button";
      detailBtn.addEventListener("click", () => openTaskDetail(t));
      opsWrap.appendChild(detailBtn);

      if (t.status === "FAILED") {
        const retryBtn = el("button", "btn btn-primary btn-sm", "重试");
        retryBtn.type = "button";
        retryBtn.addEventListener("click", () => retryTask(t.task_id));
        opsWrap.appendChild(retryBtn);
      }
      tdOps.appendChild(opsWrap);
      tr.appendChild(tdOps);

      frag.appendChild(tr);
    }
    els.tasksTbody.replaceChildren(frag);
  }

  async function openTaskDetail(task) {
    els.detailTitle.textContent = `任务明细 · ${task.task_id}`;
    const body = els.detailBody;
    body.replaceChildren();

    const metaList = el("dl");
    const pairs = [
      ["提交终端", task.client_name || "-"],
      ["采集源地址", task.url || "-"],
      ["英文标题", task.translated_title || "未生成"],
      ["主 SKU", task.main_sku || "未生成"],
      ["报价 ($)", `$${Number(task.quote_usd).toFixed(2)}`],
      ["成本 / 克重", task.cost_cny != null ? `¥${task.cost_cny} / ${task.weight_g}g` : "直接指定报价"],
      ["选定渠道", task.channel ? `${task.channel} (${task.logistics_attr || ""})` : "-"],
      ["AK 商品 ID", task.ak_product_id || "-"],
      ["AK 前台链接", task.ak_frontend_url || task.ak_direct_url || "尚未生成"],
      ["当前状态", `${statusLabel(task.status)} — ${task.stage_message || ""}`],
    ];
    for (const [k, v] of pairs) {
      const row = el("div", "field");
      row.appendChild(el("strong", "", k));
      if ((k === "AK 前台链接" || k === "采集源地址") && safeHttpUrl(v)) {
        const a = el("a", "mono", v);
        a.href = safeHttpUrl(v);
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        row.appendChild(a);
      } else {
        row.appendChild(el("span", "mono", v));
      }
      metaList.appendChild(row);
    }
    body.appendChild(metaList);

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
            exchange_rate: task.exchange_rate ?? 6.8,
            country: task.country || "巴西",
            preference: task.preference || "普货最低",
          }),
        });
        if (res.ok) {
          const calc = await res.json();
          body.appendChild(el("h3", "", "全渠道报价对照（《新报价表20230504(3)》）"));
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

  async function retryTask(taskId) {
    try {
      const res = await fetch(`/api/tasks/${encodeURIComponent(taskId)}/retry`, {
        method: "POST",
      });
      if (res.ok) {
        showToast("已重新排队", `任务 ${taskId} 已重新加入 Mac 队列`, "info");
        await fetchTasks();
      }
    } catch (err) {
      showToast("重试请求失败", err.message, "error");
    }
  }

  async function fetchTasks() {
    try {
      const res = await fetch("/api/tasks");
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
      els.sseStatusText.textContent = "Mac 节点实时同步中";
    };

    es.onerror = () => {
      els.ssePill.dataset.state = "error";
      els.sseStatusText.textContent = "等待重连 Mac 节点...";
    };

    es.addEventListener("task_update", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        upsertTask(payload.task);
        if (payload.event === "completed" && payload.task) {
          const url = payload.task.ak_frontend_url || payload.task.ak_direct_url || "";
          showToast(
            `任务 ${payload.task.task_id} 已完成`,
            `主SKU ${payload.task.main_sku || "-"} · AK链接已同步: ${url}`,
            "success"
          );
        } else if (payload.event === "failed" && payload.task) {
          showToast(
            `任务 ${payload.task.task_id} 失败`,
            payload.task.error || "执行异常",
            "error"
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

    if (els.btnDownloadPreviewXlsx) {
      els.btnDownloadPreviewXlsx.addEventListener("click", downloadPreviewXlsx);
    }

    els.manualForm.querySelectorAll('input[name="quote_mode"]').forEach((r) => {
      r.addEventListener("change", updateQuoteModeVisibility);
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
        els.dropzoneLabel.textContent = `已选择文件: ${f.name} (${Math.round(f.size / 1024)} KB)`;
        els.uploadFileInput.setCustomValidity("");
      } else {
        els.dropzoneLabel.textContent = "点击选择文件，或将报价表拖拽至此";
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
    setupValidationSync();
    setupDialog();
    bindEvents();
    updateQuoteModeVisibility();
    await loadServerInfoAndConfig();
    await refreshLiveQuote();
    await fetchTasks();
    connectSSE();
    setInterval(fetchTasks, 5000);
  }

  init();
})();
