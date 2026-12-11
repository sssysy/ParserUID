(function attachParserSettingsPage() {
  const API_PREFIX = "/api/parseruid/parser-settings";

  async function apiGet(endpoint) {
    if (!window.GsHubPlugin) {
      throw new Error("GsHubPlugin SDK 未加载");
    }
    const res = await window.GsHubPlugin.api(`${API_PREFIX}/${endpoint}`);
    if (res && typeof res.status === "number") {
      if (res.status !== 0) {
        throw new Error(res.msg || "请求失败");
      }
      return res.data;
    }
    return res;
  }

  async function apiPost(endpoint, body) {
    if (!window.GsHubPlugin) {
      throw new Error("GsHubPlugin SDK 未加载");
    }
    const res = await window.GsHubPlugin.api(`${API_PREFIX}/${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res && typeof res.status === "number") {
      if (res.status !== 0) {
        throw new Error(res.msg || "请求失败");
      }
      return res.data;
    }
    return res;
  }

  const refs = {
    primaryTabs: document.getElementById("primary-tabs"),
    tabsIndicator: document.getElementById("tabs-indicator"),
    tabs: [...document.querySelectorAll("[data-tab]")],
    panels: {
      parsers: document.getElementById("panel-parsers"),
      skins: document.getElementById("panel-skins"),
      access: document.getElementById("panel-access"),
    },
    saveStatusWrap: document.getElementById("save-status-wrap"),
    saveStatusText: document.getElementById("save-status-text"),
    discardWrap: document.getElementById("discard-wrap"),
    discardAll: document.getElementById("discard-all"),
    saveAll: document.getElementById("save-all"),
    layout: document.getElementById("parser-layout"),
    parserCount: document.getElementById("parser-count"),
    parserSearch: document.getElementById("parser-search"),
    parserSelectAll: document.getElementById("parser-select-all"),
    parserList: document.getElementById("parser-list"),
    parserDetail: document.getElementById("parser-detail"),
    parserFloatBar: document.getElementById("parser-float-bar"),
    parserFloatText: document.getElementById("parser-float-text"),
    parserFloatClear: document.getElementById("parser-float-clear"),
    parserOpenBatch: document.getElementById("parser-open-batch"),
    accessLayout: document.getElementById("access-layout"),
    accessSearch: document.getElementById("access-search"),
    accessSelectAll: document.getElementById("access-select-all"),
    accessParserList: document.getElementById("access-parser-list"),
    accessDetail: document.getElementById("access-detail"),
    accessFloatBar: document.getElementById("access-float-bar"),
    accessFloatText: document.getElementById("access-float-text"),
    accessFloatClear: document.getElementById("access-float-clear"),
    accessOpenBatch: document.getElementById("access-open-batch"),
    skinList: document.getElementById("skin-list"),
    skinMessage: document.getElementById("skin-message"),
    snackbar: document.getElementById("snackbar"),
    snackbarMessage: document.getElementById("snackbar-message"),
    confirmDialog: document.getElementById("confirm-dialog"),
    confirmDialogTitle: document.getElementById("confirm-dialog-title"),
    confirmDialogMessage: document.getElementById("confirm-dialog-message"),
    confirmDialogCancel: document.getElementById("confirm-dialog-cancel"),
    confirmDialogConfirm: document.getElementById("confirm-dialog-confirm"),
  };

  const ICONS = {
    back: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.42-1.41L7.83 13H20v-2Z"/>
      </svg>`,
    eye: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="M12 5c-5.5 0-9.5 5.5-9.5 7s4 7 9.5 7 9.5-5.5 9.5-7-4-7-9.5-7Zm0 12a5 5 0 1 1 0-10 5 5 0 0 1 0 10Zm0-8a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z"/>
      </svg>`,
    eyeOff: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="m3.27 2 18.73 18.73-1.27 1.27L18.73 20H12C6.5 20 2.5 14.5 2.5 13c.45-.85 1.5-2.37 3.1-3.69L2 5.73 3.27 4.46 21.73 22.92l-1.27 1.27L18.73 22.46M12 7c5.5 0 9.5 5.5 9.5 7 0 .54-.8 1.88-2.2 3.12l-2.3-2.3A5 5 0 0 0 10.18 8.9L8.43 7.15A10.4 10.4 0 0 1 12 6.87M7.15 8.43l1.75 1.75A5 5 0 0 0 14.82 16l1.75 1.75A10.4 10.4 0 0 1 12 18.13c-5.5 0-9.5-5.5-9.5-7 0-.54.8-1.88 2.2-3.12Z"/>
      </svg>`,
    check: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="m9.55 17.55-5.1-5.1L6 10.9l3.55 3.55L18 6.9l1.55 1.55-9.99 9.1Z"/>
      </svg>`,
    arrowDown: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="m7 10 5 5 5-5H7Z"/>
      </svg>`,
    close: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="m6.7 5.3 5.3 5.29 5.3-5.3 1.4 1.42-5.29 5.3 5.3 5.29-1.42 1.42-5.3-5.3-5.29 5.3-1.42-1.42 5.3-5.3-5.3-5.29 1.42-1.42Z"/>
      </svg>`,
    plus: `
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path fill="currentColor" d="M11 13H5v-2h6V5h2v6h6v2h-6v6h-2v-6Z"/>
      </svg>`,
  };

  const state = {
    activeTab: "parsers",
    parsers: [],
    parserOrder: [],
    accessOrder: [],
    selectedNames: new Set(),
    drafts: new Map(),
    query: "",
    accessQuery: "",
    loadError: "",
    saving: false,
    detailModeKey: "",
    accessDetailModeKey: "",
    parserRowMap: new Map(),
    accessRowMap: new Map(),
    accessSectionControllers: new Map(),
    accessWarnBanner: null,
    accessSelectedChipsEl: null,
    parserSelectedChipsEl: null,
    secretMetaUpdaters: [],
  };

  let skinData = {
    current: "default",
    skins: [
      {
        name: "default",
        display_name: "默认皮肤",
        version: "",
        source: "builtin",
        broken: false,
      },
    ],
    editable: false,
    message: "正在读取皮肤设置...",
  };

  let snackbarTimer = 0;
  let dialogResolver = null;
  let dialogReturnFocus = null;

  function cloneValue(value) {
    return Array.isArray(value) ? [...value] : value;
  }

  function cloneValues(values) {
    return Object.fromEntries(
      Object.entries(values).map(([key, value]) => [key, cloneValue(value)]),
    );
  }

  function valueKey(value) {
    return JSON.stringify(value ?? null);
  }

  function createElement(tagName, className, text) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function escapeHtml(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function showSnackbar(message, duration = 3200) {
    window.clearTimeout(snackbarTimer);
    refs.snackbarMessage.textContent = message;
    refs.snackbar.classList.add("is-visible");
    snackbarTimer = window.setTimeout(() => {
      refs.snackbar.classList.remove("is-visible");
    }, duration);
  }

  function dismissConfirmDialog(confirmed) {
    if (!dialogResolver) return;
    const resolve = dialogResolver;
    dialogResolver = null;
    refs.confirmDialog.classList.remove("is-open");
    refs.confirmDialog.setAttribute("aria-hidden", "true");
    if (
      dialogReturnFocus instanceof HTMLElement &&
      dialogReturnFocus.isConnected
    ) {
      dialogReturnFocus.focus({ preventScroll: true });
    }
    dialogReturnFocus = null;
    resolve(confirmed);
  }

  function showConfirmDialog({ title, message, confirmLabel = "确认" }) {
    if (dialogResolver) {
      dismissConfirmDialog(false);
    }
    return new Promise((resolve) => {
      dialogResolver = resolve;
      dialogReturnFocus =
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
      refs.confirmDialogTitle.textContent = title;
      refs.confirmDialogMessage.textContent = message;
      refs.confirmDialogConfirm.textContent = confirmLabel;
      refs.confirmDialog.setAttribute("aria-hidden", "false");
      refs.confirmDialog.classList.add("is-open");
      window.requestAnimationFrame(() => {
        if (!dialogResolver) return;
        refs.confirmDialogCancel.focus({ preventScroll: true });
      });
    });
  }

  function bindConfirmDialog() {
    refs.confirmDialogCancel.addEventListener("click", () => {
      dismissConfirmDialog(false);
    });
    refs.confirmDialogConfirm.addEventListener("click", () => {
      dismissConfirmDialog(true);
    });
    refs.confirmDialog.addEventListener("click", (event) => {
      if (event.target === refs.confirmDialog) {
        dismissConfirmDialog(false);
      }
    });
    refs.confirmDialog.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        dismissConfirmDialog(false);
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = [
        ...refs.confirmDialog.querySelectorAll(
          "button:not(:disabled), [tabindex]:not([tabindex='-1'])",
        ),
      ];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  /* ========== 数据标准化与草稿状态 ========== */
  function normalizeAccessIds(values) {
    if (!Array.isArray(values)) return [];
    return [
      ...new Set(
        values
          .filter((value) => typeof value === "string")
          .map((value) => value.trim())
          .filter((value) => value.length > 0),
      ),
    ];
  }

  function createDraft(parser) {
    const values = {};
    for (const field of parser.fields) {
      const saved = parser.values?.[field.key];
      values[field.key] = cloneValue(
        saved === undefined ? field.default : saved,
      );
    }
    return {
      enabled: Boolean(parser.enabled),
      baseEnabled: Boolean(parser.enabled),
      values,
      baseValues: cloneValues(values),
      clearedSecrets: new Set(),
    };
  }

  function getDraft(parser) {
    let draft = state.drafts.get(parser.name);
    if (!draft) {
      draft = createDraft(parser);
      state.drafts.set(parser.name, draft);
    }
    return draft;
  }

  function getChangedKeys(draft) {
    const changed = Object.keys(draft.values).filter(
      (key) => valueKey(draft.values[key]) !== valueKey(draft.baseValues[key]),
    );
    for (const key of draft.clearedSecrets) {
      if (!changed.includes(key)) changed.push(key);
    }
    return changed;
  }

  function isDraftDirty(draft) {
    return (
      draft.enabled !== draft.baseEnabled || getChangedKeys(draft).length > 0
    );
  }

  function isAccessDirty(parser) {
    return (
      Boolean(parser.whitelist_enabled) !== Boolean(parser.base_whitelist_enabled) ||
      valueKey(parser.whitelist) !== valueKey(parser.base_whitelist) ||
      valueKey(parser.blacklist) !== valueKey(parser.base_blacklist) ||
      Boolean(parser.private_whitelist_enabled) !==
        Boolean(parser.base_private_whitelist_enabled) ||
      valueKey(parser.private_whitelist) !== valueKey(parser.base_private_whitelist) ||
      valueKey(parser.private_blacklist) !== valueKey(parser.base_private_blacklist)
    );
  }

  function getParserByName(name) {
    return state.parsers.find((parser) => parser.name === name);
  }

  function selectedParsers() {
    return state.parsers.filter((parser) => state.selectedNames.has(parser.name));
  }

  function isBatchMode() {
    return state.selectedNames.size >= 2;
  }

  function isMobileView() {
    return window.matchMedia("(max-width: 840px)").matches;
  }

  function computeSortedParserNames() {
    return [...state.parsers]
      .sort((left, right) => {
        const enabledDelta = Number(right.enabled) - Number(left.enabled);
        if (enabledDelta) return enabledDelta;
        return left.display_name.localeCompare(right.display_name, "zh-CN");
      })
      .map((parser) => parser.name);
  }

  function computeAccessOrderNames() {
    return [...state.parsers]
      .sort((left, right) =>
        left.display_name.localeCompare(right.display_name, "zh-CN"),
      )
      .map((parser) => parser.name);
  }

  function getVisibleNames(orderNames, rawQuery) {
    const query = rawQuery.trim().toLowerCase();
    if (!query) return orderNames;
    return orderNames.filter((name) => {
      const parser = getParserByName(name);
      return (
        parser &&
        (parser.name.toLowerCase().includes(query) ||
          parser.display_name.toLowerCase().includes(query))
      );
    });
  }

  function computeCommonFields(targets) {
    if (!targets.length) return [];
    const firstFields = targets[0].fields.filter((field) => !field.secret);
    const common = [];
    for (const field of firstFields) {
      let matchedAll = true;
      const baseHint = (field.hint || "").trim();
      let sameHint = Boolean(baseHint);
      for (let index = 1; index < targets.length; index += 1) {
        const candidate = targets[index].fields.find(
          (item) =>
            item.key === field.key &&
            !item.secret &&
            item.type === field.type,
        );
        if (!candidate) {
          matchedAll = false;
          break;
        }
        if (field.type === "select") {
          const leftOpts = field.options || [];
          const rightOpts = candidate.options || [];
          const sameOptions =
            leftOpts.length === rightOpts.length &&
            leftOpts.every((opt, optIdx) => opt === rightOpts[optIdx]);
          if (!sameOptions) {
            matchedAll = false;
            break;
          }
        }
        if (sameHint && (candidate.hint || "").trim() !== baseHint) {
          sameHint = false;
        }
      }
      if (matchedAll) {
        common.push({
          ...field,
          hint: sameHint ? baseHint : null,
        });
      }
    }
    return common;
  }

  function dirtyEntries() {
    return state.parsers
      .map((parser) => ({ parser, draft: getDraft(parser) }))
      .filter(({ draft }) => isDraftDirty(draft));
  }

  function dirtyAccessEntries() {
    return state.parsers.filter(isAccessDirty);
  }

  /* ========== Tab 滑动指示条与切换 ========== */
  function updateTabIndicator(instant = false) {
    const activeBtn = refs.tabs.find((tab) => tab.dataset.tab === state.activeTab);
    if (!activeBtn) return;
    if (instant) {
      refs.tabsIndicator.style.transition = "none";
    }
    refs.tabsIndicator.style.width = `${activeBtn.offsetWidth}px`;
    refs.tabsIndicator.style.transform = `translateX(${activeBtn.offsetLeft}px)`;
    if (instant) {
      void refs.tabsIndicator.offsetWidth;
      refs.tabsIndicator.style.transition = "";
    }
  }

  function setActiveTab(name, updateHash = true) {
    const active =
      name === "skins" ? "skins" : name === "access" ? "access" : "parsers";
    const changed = state.activeTab !== active;
    state.activeTab = active;
    for (const tab of refs.tabs) {
      const selected = tab.dataset.tab === active;
      tab.classList.toggle("is-active", selected);
      tab.setAttribute("aria-selected", selected ? "true" : "false");
    }
    for (const [panelName, panel] of Object.entries(refs.panels)) {
      const isShow = panelName === active;
      panel.hidden = !isShow;
      panel.classList.remove("is-entering");
      if (isShow && changed) {
        void panel.offsetWidth;
        panel.classList.add("is-entering");
      }
    }
    updateTabIndicator(!changed);
    if (updateHash && window.location.hash !== `#${active}`) {
      history.replaceState(null, "", `#${active}`);
    }
  }

  /* ========== 顶部全局保存栏 ========== */
  function refreshGlobalSaveState() {
    const dirty = dirtyEntries();
    const dirtyAccess = dirtyAccessEntries();
    const count = dirty.length + dirtyAccess.length;
    const hasDirty = count > 0;

    refs.saveAll.disabled = !hasDirty || state.saving;
    refs.saveAll.textContent = state.saving
      ? "保存中"
      : isBatchMode()
        ? "批量保存"
        : "保存";

    if (hasDirty) {
      refs.saveStatusText.textContent = `${count} 项设置未保存`;
    }
    const showDirtyControls = hasDirty && !state.saving;
    refs.saveStatusWrap.classList.toggle("is-visible", showDirtyControls);
    refs.saveStatusWrap.setAttribute(
      "aria-hidden",
      showDirtyControls ? "false" : "true",
    );
    refs.discardWrap.classList.toggle("is-visible", showDirtyControls);
    refs.discardWrap.setAttribute(
      "aria-hidden",
      showDirtyControls ? "false" : "true",
    );
    refs.discardAll.tabIndex = showDirtyControls ? 0 : -1;
  }

  /* ========== 选中状态与勾选框同步 ========== */
  function syncAllSelectionUI() {
    for (const [name, row] of state.parserRowMap.entries()) {
      const selected = state.selectedNames.has(name);
      row.classList.toggle("is-selected", selected);
      row
        .querySelector(".parser-item")
        ?.setAttribute("aria-selected", selected ? "true" : "false");
      const checkBtn = row.querySelector(".parser-check-btn");
      if (checkBtn) {
        checkBtn.classList.toggle("is-checked", selected);
        checkBtn.setAttribute("aria-checked", selected ? "true" : "false");
      }
    }
    for (const [name, row] of state.accessRowMap.entries()) {
      const selected = state.selectedNames.has(name);
      row.classList.toggle("is-selected", selected);
      row
        .querySelector(".parser-item")
        ?.setAttribute("aria-selected", selected ? "true" : "false");
      const checkBtn = row.querySelector(".parser-check-btn");
      if (checkBtn) {
        checkBtn.classList.toggle("is-checked", selected);
        checkBtn.setAttribute("aria-checked", selected ? "true" : "false");
      }
    }

    const visibleParsers = getVisibleNames(state.parserOrder, state.query);
    const allParsersSelected =
      visibleParsers.length > 0 &&
      visibleParsers.every((name) => state.selectedNames.has(name));
    refs.parserSelectAll.textContent = allParsersSelected ? "取消全选" : "全选";
    refs.parserSelectAll.disabled = visibleParsers.length === 0;

    const visibleAccess = getVisibleNames(state.accessOrder, state.accessQuery);
    const allAccessSelected =
      visibleAccess.length > 0 &&
      visibleAccess.every((name) => state.selectedNames.has(name));
    refs.accessSelectAll.textContent = allAccessSelected ? "取消全选" : "全选";
    refs.accessSelectAll.disabled = visibleAccess.length === 0;

    const batch = isBatchMode();
    const count = state.selectedNames.size;
    if (batch) {
      const label = `已选 ${count} 项 · 批量设置`;
      refs.parserFloatText.textContent = label;
      refs.accessFloatText.textContent = label;
    }
    refs.parserFloatBar.classList.toggle("is-visible", batch);
    refs.parserFloatBar.setAttribute("aria-hidden", batch ? "false" : "true");
    refs.accessFloatBar.classList.toggle("is-visible", batch);
    refs.accessFloatBar.setAttribute("aria-hidden", batch ? "false" : "true");

    if (count === 0) {
      refs.layout.classList.remove("is-detail-open");
      refs.accessLayout.classList.remove("is-detail-open");
    }

    refreshGlobalSaveState();
  }

  function singleSelectParser(name, fromTab) {
    const alreadyOnly =
      state.selectedNames.size === 1 && state.selectedNames.has(name);
    if (!alreadyOnly) {
      state.selectedNames.clear();
      state.selectedNames.add(name);
    }
    if (isMobileView()) {
      if (fromTab === "access") {
        refs.accessLayout.classList.add("is-detail-open");
        refs.accessDetail.scrollTop = 0;
      } else {
        refs.layout.classList.add("is-detail-open");
        refs.parserDetail.scrollTop = 0;
      }
    }
    syncAllSelectionUI();
    syncParserDetail();
    syncAccessDetail();
  }

  function toggleParserCheckbox(name) {
    if (state.selectedNames.has(name)) {
      state.selectedNames.delete(name);
    } else {
      state.selectedNames.add(name);
    }
    syncAllSelectionUI();
    syncParserDetail();
    syncAccessDetail();
  }

  function toggleSelectAllVisible(orderNames, rawQuery) {
    const visible = getVisibleNames(orderNames, rawQuery);
    if (!visible.length) return;
    const allSelected = visible.every((name) => state.selectedNames.has(name));
    for (const name of visible) {
      if (allSelected) {
        state.selectedNames.delete(name);
      } else {
        state.selectedNames.add(name);
      }
    }
    syncAllSelectionUI();
    syncParserDetail();
    syncAccessDetail();
  }

  function clearAllSelected() {
    if (state.selectedNames.size === 0) return;
    state.selectedNames.clear();
    syncAllSelectionUI();
    syncParserDetail();
    syncAccessDetail();
  }

  /* ========== 左侧列表构建与局部原地更新 ========== */
  function createRowCheckButton(parser) {
    const button = createElement("button", "parser-check-btn");
    button.type = "button";
    button.setAttribute("role", "checkbox");
    button.setAttribute("aria-checked", "false");
    button.setAttribute("aria-label", `勾选 ${parser.display_name}`);
    const box = createElement("span", "parser-checkbox");
    box.setAttribute("aria-hidden", "true");
    box.innerHTML = ICONS.check;
    button.append(box);
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleParserCheckbox(parser.name);
    });
    return button;
  }

  function updateParserCountHeader() {
    if (state.loadError) {
      refs.parserCount.textContent = "加载失败";
      return;
    }
    const total = state.parsers.length;
    const enabled = state.parsers.filter(
      (parser) => getDraft(parser).enabled,
    ).length;
    refs.parserCount.textContent = `${enabled} / ${total} 已启用`;
  }

  function buildInitialParserList() {
    refs.parserList.replaceChildren();
    state.parserRowMap.clear();
    updateParserCountHeader();

    if (!state.parserOrder.length) {
      refs.parserList.append(
        createElement("p", "empty-state", "没有可用的解析器。"),
      );
      return;
    }

    state.parserOrder.forEach((name, index) => {
      const parser = getParserByName(name);
      if (!parser) return;
      const draft = getDraft(parser);
      const row = createElement("div", "parser-item-row is-initial-enter");
      row.dataset.name = parser.name;
      row.style.setProperty("--item-index", String(Math.min(index, 8)));

      const item = createElement("button", "parser-item");
      item.type = "button";
      item.dataset.name = parser.name;
      item.setAttribute("role", "option");
      item.setAttribute(
        "aria-label",
        `${parser.display_name}，${draft.enabled ? "已启用" : "已停用"}`,
      );

      const copy = createElement("span", "parser-copy");
      const nameLine = createElement("span", "parser-name-line");
      const stateDot = createElement(
        "span",
        draft.enabled
          ? "parser-state-dot is-enabled"
          : "parser-state-dot is-disabled",
      );
      stateDot.setAttribute("aria-hidden", "true");
      nameLine.append(
        stateDot,
        createElement("span", "parser-name", parser.display_name),
      );
      copy.append(nameLine);

      const badge = createElement("span", "draft-badge");
      badge.title = "有未保存更改";
      item.append(copy, badge);

      item.addEventListener("click", () => {
        singleSelectParser(parser.name, "parsers");
      });
      row.addEventListener(
        "animationend",
        () => row.classList.remove("is-initial-enter"),
        { once: true },
      );
      row.append(item, createRowCheckButton(parser));
      refs.parserList.append(row);
      state.parserRowMap.set(parser.name, row);
    });
    applyListFilter("parsers");
  }

  function patchParserRow(name) {
    const parser = getParserByName(name);
    const row = state.parserRowMap.get(name);
    if (!parser || !row) return;
    const draft = getDraft(parser);
    const dot = row.querySelector(".parser-state-dot");
    dot?.classList.toggle("is-enabled", draft.enabled);
    dot?.classList.toggle("is-disabled", !draft.enabled);
    row
      .querySelector(".parser-item")
      ?.setAttribute(
        "aria-label",
        `${parser.display_name}，${draft.enabled ? "已启用" : "已停用"}`,
      );
    row
      .querySelector(".draft-badge")
      ?.classList.toggle("is-visible", isDraftDirty(draft));
    updateParserCountHeader();
  }

  // 保存或撤销后启用状态变更引起排序变化时，通过 FLIP 平滑移动现有行
  function flipReorderParserList(nextOrder) {
    const same =
      nextOrder.length === state.parserOrder.length &&
      nextOrder.every((name, idx) => name === state.parserOrder[idx]);
    if (same) return;

    const firstRects = new Map();
    for (const [name, row] of state.parserRowMap.entries()) {
      firstRects.set(name, row.getBoundingClientRect());
    }

    state.parserOrder = nextOrder;
    for (const name of nextOrder) {
      const row = state.parserRowMap.get(name);
      if (row) refs.parserList.append(row);
    }

    for (const [name, row] of state.parserRowMap.entries()) {
      const first = firstRects.get(name);
      const last = row.getBoundingClientRect();
      if (!first) continue;
      const dy = first.top - last.top;
      if (Math.abs(dy) > 0.5) {
        row.style.transition = "none";
        row.style.transform = `translateY(${dy}px)`;
      }
    }

    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        for (const row of state.parserRowMap.values()) {
          if (!row.style.transform) continue;
          row.style.transition = "transform 320ms cubic-bezier(0.2, 0, 0, 1)";
          row.style.transform = "";
          row.addEventListener(
            "transitionend",
            () => {
              row.style.transition = "";
            },
            { once: true },
          );
        }
      });
    });
  }

  function formatAccessMeta(parser) {
    const groupSummary = parser.whitelist_enabled
      ? `群白名单 ${parser.whitelist.length}${parser.whitelist.length === 0 ? " · 全拦" : ""}`
      : `群黑名单 ${parser.blacklist.length}`;
    const privateSummary = parser.private_whitelist_enabled
      ? `私白名单 ${parser.private_whitelist.length}${parser.private_whitelist.length === 0 ? " · 全拦" : ""}`
      : `私黑名单 ${parser.private_blacklist.length}`;
    return `${groupSummary} / ${privateSummary}`;
  }

  function buildInitialAccessList() {
    refs.accessParserList.replaceChildren();
    state.accessRowMap.clear();

    if (!state.accessOrder.length) {
      refs.accessParserList.append(
        createElement("p", "empty-state", "没有可用的解析器。"),
      );
      return;
    }

    state.accessOrder.forEach((name, index) => {
      const parser = getParserByName(name);
      if (!parser) return;
      const row = createElement("div", "parser-item-row is-initial-enter");
      row.dataset.name = parser.name;
      row.style.setProperty("--item-index", String(Math.min(index, 8)));

      const item = createElement("button", "parser-item");
      item.type = "button";
      item.dataset.name = parser.name;
      item.setAttribute("role", "option");

      const copy = createElement("span", "parser-copy");
      copy.append(
        createElement("span", "parser-name", parser.display_name),
        createElement("span", "parser-meta", formatAccessMeta(parser)),
      );

      const badge = createElement("span", "draft-badge");
      badge.title = "有未保存更改";
      item.append(copy, badge);

      item.addEventListener("click", () => {
        singleSelectParser(parser.name, "access");
      });
      row.addEventListener(
        "animationend",
        () => row.classList.remove("is-initial-enter"),
        { once: true },
      );
      row.append(item, createRowCheckButton(parser));
      refs.accessParserList.append(row);
      state.accessRowMap.set(parser.name, row);
    });
    applyListFilter("access");
  }

  function patchAccessRow(name) {
    const parser = getParserByName(name);
    const row = state.accessRowMap.get(name);
    if (!parser || !row) return;
    const metaEl = row.querySelector(".parser-meta");
    if (metaEl) metaEl.textContent = formatAccessMeta(parser);
    row
      .querySelector(".draft-badge")
      ?.classList.toggle("is-visible", isAccessDirty(parser));
  }

  function applyListFilter(which) {
    const isAccess = which === "access";
    const listEl = isAccess ? refs.accessParserList : refs.parserList;
    const rowMap = isAccess ? state.accessRowMap : state.parserRowMap;
    const order = isAccess ? state.accessOrder : state.parserOrder;
    const query = isAccess ? state.accessQuery : state.query;
    const visibleSet = new Set(getVisibleNames(order, query));

    for (const [name, row] of rowMap.entries()) {
      row.classList.toggle("is-filtered-out", !visibleSet.has(name));
    }

    let emptyEl = listEl.querySelector(".js-filter-empty");
    if (order.length > 0 && visibleSet.size === 0) {
      if (!emptyEl) {
        emptyEl = createElement(
          "p",
          "empty-state js-filter-empty",
          "没有匹配的解析器。",
        );
        listEl.append(emptyEl);
      }
    } else if (emptyEl) {
      emptyEl.remove();
    }
    syncAllSelectionUI();
  }

  /* ========== 药丸形表单控件 ========== */
  function createSwitch(checked, onChange, label) {
    const wrapper = createElement("span", "switch");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = checked;
    input.setAttribute("aria-label", label);
    input.addEventListener("change", () => onChange(input.checked));
    wrapper.append(input, createElement("span", "switch-track"));
    return { wrapper, input };
  }

  function createSettingCopy(labelText, hintText, forId) {
    const copy = createElement("div", "setting-copy");
    const label = createElement("label", "setting-label", labelText);
    if (forId) label.htmlFor = forId;
    copy.append(label);
    if (hintText) {
      copy.append(createElement("p", "setting-hint", hintText));
    }
    return copy;
  }

  function makePillInput({
    id,
    type = "text",
    value,
    placeholder = "",
    onInput,
    step,
    inputMode,
    ariaLabel,
    tall = false,
  }) {
    const wrapper = createElement(
      "div",
      `pill-field${tall ? " pill-field--tall" : ""}`,
    );
    const input = document.createElement("input");
    input.id = id;
    input.type = type;
    input.value = value;
    input.placeholder = placeholder;
    input.autocomplete = "off";
    if (step) input.step = step;
    if (inputMode) input.inputMode = inputMode;
    if (ariaLabel) input.setAttribute("aria-label", ariaLabel);

    input.addEventListener("input", () => {
      onInput(input.value);
    });

    wrapper.append(input);
    return { wrapper, input };
  }

  function makePillTextarea({ id, value, placeholder = "", onInput }) {
    const wrapper = createElement("div", "pill-textarea");
    const textarea = document.createElement("textarea");
    textarea.id = id;
    textarea.value = value;
    textarea.rows = 3;
    textarea.placeholder = placeholder;

    textarea.addEventListener("input", () => {
      onInput(textarea.value);
    });

    wrapper.append(textarea);
    return { wrapper, textarea };
  }

  function makePillSelect({
    id,
    options,
    value,
    placeholder = "请选择",
    onChange,
  }) {
    const wrapper = createElement("div", "pill-select");
    const trigger = createElement("button", "pill-select__trigger");
    trigger.type = "button";
    trigger.id = id;
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");

    let selectedValue = value || "";
    const selectValue = createElement(
      "span",
      `pill-select__value${selectedValue ? "" : " is-placeholder"}`,
      selectedValue || placeholder,
    );
    const arrow = createElement("span", "select-arrow");
    arrow.innerHTML = ICONS.arrowDown;
    trigger.append(selectValue, arrow);

    const menu = createElement("div", "pill-select__menu");
    menu.setAttribute("role", "listbox");

    const focusables = [];

    function closeMenu({ restoreFocus = false } = {}) {
      wrapper.classList.remove("is-open");
      trigger.setAttribute("aria-expanded", "false");
      if (restoreFocus) trigger.focus();
    }

    function openMenu() {
      for (const other of document.querySelectorAll(".pill-select.is-open")) {
        if (other !== wrapper) {
          other.dispatchEvent(new CustomEvent("close-select"));
        }
      }
      const rect = trigger.getBoundingClientRect();
      const estimatedHeight = Math.min(options.length * 40 + 16, 320);
      menu.classList.toggle(
        "is-above",
        rect.bottom + estimatedHeight > window.innerHeight - 12 &&
          rect.top > window.innerHeight - rect.bottom,
      );
      wrapper.classList.add("is-open");
      trigger.setAttribute("aria-expanded", "true");
      const selected = menu.querySelector('[aria-selected="true"]');
      (selected || focusables[0])?.focus();
    }

    for (const optionValue of options) {
      const option = createElement("button", "select-option");
      option.type = "button";
      option.setAttribute("role", "option");
      option.setAttribute(
        "aria-selected",
        optionValue === selectedValue ? "true" : "false",
      );
      option.dataset.value = optionValue;
      const check = createElement("span", "select-option__check");
      check.innerHTML = ICONS.check;
      option.append(createElement("span", "", optionValue), check);
      option.addEventListener("click", () => {
        selectedValue = optionValue;
        selectValue.textContent = optionValue;
        selectValue.classList.remove("is-placeholder");
        for (const item of menu.querySelectorAll(".select-option")) {
          item.setAttribute(
            "aria-selected",
            item.dataset.value === selectedValue ? "true" : "false",
          );
        }
        closeMenu({ restoreFocus: true });
        onChange(selectedValue);
      });
      option.addEventListener("keydown", (event) => {
        const index = focusables.indexOf(option);
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          const direction = event.key === "ArrowDown" ? 1 : -1;
          focusables[
            (index + direction + focusables.length) % focusables.length
          ]?.focus();
        } else if (event.key === "Escape") {
          event.preventDefault();
          closeMenu({ restoreFocus: true });
        }
      });
      focusables.push(option);
      menu.append(option);
    }

    wrapper.addEventListener("close-select", () => closeMenu());
    trigger.addEventListener("click", (event) => {
      event.stopPropagation();
      if (wrapper.classList.contains("is-open")) closeMenu();
      else openMenu();
    });
    trigger.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openMenu();
      } else if (event.key === "Escape") {
        closeMenu();
      }
    });
    trigger.addEventListener("blur", () => {
      window.setTimeout(() => {
        if (
          !wrapper.contains(document.activeElement) &&
          wrapper.classList.contains("is-open")
        ) {
          closeMenu();
        }
      }, 80);
    });

    wrapper.append(trigger, menu);
    return { wrapper, trigger, closeMenu };
  }

  /* ========== 批量模式顶部已选标签增量动画 ========== */
  function diffSelectedChips(container, targets) {
    if (!container) return;
    const targetNames = new Set(targets.map((parser) => parser.name));
    const existing = new Map();
    for (const chip of container.querySelectorAll(
      ".selected-chip:not(.is-leaving)",
    )) {
      existing.set(chip.dataset.name, chip);
    }
    for (const [name, chip] of existing.entries()) {
      if (!targetNames.has(name)) {
        chip.style.maxWidth = `${chip.offsetWidth}px`;
        void chip.offsetWidth;
        chip.classList.add("is-leaving");
        chip.addEventListener("transitionend", () => chip.remove(), {
          once: true,
        });
        window.setTimeout(() => chip.remove(), 260);
      }
    }
    for (const parser of targets) {
      if (!existing.has(parser.name)) {
        const chip = createElement(
          "span",
          "selected-chip is-entering",
          parser.display_name,
        );
        chip.dataset.name = parser.name;
        chip.addEventListener(
          "animationend",
          () => chip.classList.remove("is-entering"),
          { once: true },
        );
        container.append(chip);
      }
    }
  }

  function updateHeaderEnableState(checked, batch) {
    const stateEl = refs.parserDetail.querySelector("#detail-enable-state");
    if (!stateEl) return;
    stateEl.textContent = batch
      ? checked
        ? "全部启用"
        : "启用"
      : checked
        ? "已启用"
        : "已停用";
    stateEl.classList.toggle("is-enabled", checked);
  }

  /* ========== Tab 1：解析器配置右侧详情 ========== */
  function syncParserDetail(forceRebuild = false) {
    refs.parserDetail.setAttribute("aria-busy", "false");
    if (state.loadError) {
      state.detailModeKey = "__error__";
      state.parserSelectedChipsEl = null;
      state.secretMetaUpdaters = [];
      refs.parserDetail.innerHTML = `
        <div class="empty-state">
          <p>${escapeHtml(state.loadError)}</p>
        </div>`;
      return;
    }

    const targets = selectedParsers();
    const batch = targets.length >= 2;
    const modeKey =
      targets.length === 0
        ? "__empty__"
        : batch
          ? "__batch__"
          : `single:${targets[0].name}`;

    if (!forceRebuild && batch && state.detailModeKey === "__batch__") {
      const sub = refs.parserDetail.querySelector(".js-batch-subtitle");
      if (sub) {
        sub.textContent = `已选 ${targets.length} 个解析器 · 仅展示共同非敏感配置项`;
      }
      diffSelectedChips(state.parserSelectedChipsEl, targets);
      const enabledInput = refs.parserDetail.querySelector("#parser-enabled");
      const allEnabled = targets.every((item) => getDraft(item).enabled);
      if (enabledInput) {
        enabledInput.checked = allEnabled;
      }
      updateHeaderEnableState(allEnabled, true);
      renderParserFieldSections(
        refs.parserDetail.querySelector(".js-parser-sections"),
        targets,
        true,
      );
      return;
    }

    if (!forceRebuild && modeKey === state.detailModeKey) return;
    state.detailModeKey = modeKey;
    state.secretMetaUpdaters = [];

    if (!targets.length) {
      state.parserSelectedChipsEl = null;
      refs.parserDetail.innerHTML = `
        <div class="empty-state">
          <p>未选中任何解析器。<br/>点击左侧解析器进行单选配置，或勾选多个进入批量设置。</p>
        </div>`;
      return;
    }

    const parser = targets[0];
    const draft = getDraft(parser);
    const enabledChecked = batch
      ? targets.every((item) => getDraft(item).enabled)
      : draft.enabled;
    const enableLabelText = batch
      ? enabledChecked
        ? "全部启用"
        : "启用"
      : enabledChecked
        ? "已启用"
        : "已停用";

    refs.parserDetail.innerHTML = `
      <div class="detail-shell is-entering">
        <header class="detail-header">
          <div class="detail-title-row">
            <button
              class="icon-button back-button"
              id="detail-back"
              type="button"
              aria-label="返回解析器列表"
              title="返回"
            >
              ${ICONS.back}
            </button>
            <div class="detail-heading">
              <h1>${batch ? "批量设置" : escapeHtml(parser.display_name)}</h1>
              <p class="js-batch-subtitle">${
                batch
                  ? `已选 ${targets.length} 个解析器 · 仅展示共同非敏感配置项`
                  : escapeHtml(parser.name)
              }</p>
            </div>
            <label
              class="header-enable-toggle"
              for="parser-enabled"
              title="${batch ? "批量启用或停用所选解析器" : "启用或停用该解析器"}"
            >
              <span
                class="header-enable-state ${enabledChecked ? "is-enabled" : ""}"
                id="detail-enable-state"
              >${enableLabelText}</span>
              <span class="switch">
                <input
                  id="parser-enabled"
                  type="checkbox"
                  ${enabledChecked ? "checked" : ""}
                  aria-label="${
                    batch
                      ? "批量启用解析器"
                      : `启用 ${escapeHtml(parser.display_name)}`
                  }"
                />
                <span class="switch-track"></span>
              </span>
            </label>
          </div>
        </header>

        <div class="detail-body">
          ${batch ? '<div class="selected-chips js-parser-selected-chips"></div>' : ""}
          <div class="js-parser-sections"></div>
        </div>
      </div>`;

    const shell = refs.parserDetail.querySelector(".detail-shell");
    shell?.addEventListener(
      "animationend",
      () => shell.classList.remove("is-entering"),
      { once: true },
    );

    refs.parserDetail
      .querySelector("#detail-back")
      ?.addEventListener("click", () => {
        refs.layout.classList.remove("is-detail-open");
      });

    if (batch) {
      state.parserSelectedChipsEl = refs.parserDetail.querySelector(
        ".js-parser-selected-chips",
      );
      for (const item of targets) {
        const chip = createElement("span", "selected-chip", item.display_name);
        chip.dataset.name = item.name;
        state.parserSelectedChipsEl.append(chip);
      }
    } else {
      state.parserSelectedChipsEl = null;
    }

    renderParserFieldSections(
      refs.parserDetail.querySelector(".js-parser-sections"),
      targets,
      batch,
    );

    const enabled = refs.parserDetail.querySelector("#parser-enabled");
    if (enabled) {
      enabled.addEventListener("change", () => {
        const activeTargets = selectedParsers();
        for (const item of activeTargets) {
          getDraft(item).enabled = enabled.checked;
          patchParserRow(item.name);
        }
        updateHeaderEnableState(enabled.checked, activeTargets.length >= 2);
        refreshGlobalSaveState();
      });
    }
  }

  function renderParserFieldSections(container, targets, batch) {
    if (!container) return;
    state.secretMetaUpdaters = [];
    container.replaceChildren();

    const allFields = batch ? computeCommonFields(targets) : targets[0].fields;
    const commonFields = allFields.filter((field) => Boolean(field.builtin));
    const platformRegular = allFields.filter(
      (field) => !field.builtin && !field.secret,
    );
    const platformSecret = batch
      ? []
      : allFields.filter((field) => !field.builtin && field.secret);
    const platformFields = [...platformRegular, ...platformSecret];

    if (!commonFields.length && !platformFields.length) {
      container.append(
        createElement(
          "p",
          "setting-hint",
          batch
            ? "当前所选解析器暂无其他共同非敏感配置项，可直接在右上角批量切换启停。"
            : "该解析器暂无可配置项。",
        ),
      );
      return;
    }

    const idPrefix = batch ? "batch" : targets[0].name;
    const singleParser = targets[0];
    const singleDraft = getDraft(singleParser);

    const appendSection = (title, fields) => {
      if (!fields.length) return;
      const section = createElement("section", "field-section");
      const header = createElement("header", "field-section__header");
      header.append(createElement("h2", "", title));
      section.append(header);

      for (const field of fields) {
        if (!batch && field.secret) {
          section.append(renderSecretField(field, singleDraft, singleParser));
          continue;
        }
        const values = targets.map((item) => getDraft(item).values[field.key]);
        const mixed =
          batch && new Set(values.map((val) => valueKey(val))).size > 1;
        const currentValue = mixed
          ? field.type === "bool"
            ? false
            : field.type === "list"
              ? []
              : ""
          : values[0];
        const onUpdate = (nextValue) => {
          const activeTargets = selectedParsers();
          for (const item of activeTargets) {
            getDraft(item).values[field.key] = cloneValue(nextValue);
            patchParserRow(item.name);
          }
          refreshGlobalSaveState();
        };
        section.append(
          field.type === "bool"
            ? renderBooleanField(field, currentValue, onUpdate, idPrefix)
            : renderInputField(field, currentValue, onUpdate, idPrefix, mixed),
        );
      }
      container.append(section);
    };

    appendSection("通用配置", commonFields);
    appendSection(batch ? "共同平台配置" : "平台配置", platformFields);
  }

  function renderBooleanField(field, value, onUpdate, idPrefix) {
    const id = `field-${idPrefix}-${field.key}`.replace(/[^a-zA-Z0-9_-]/g, "-");
    const row = createElement("div", "setting-row setting-row--switch");
    const copy = createSettingCopy(field.label, field.hint, id);
    const control = createSwitch(Boolean(value), onUpdate, field.label);
    control.input.id = id;
    row.append(copy, control.wrapper);
    return row;
  }

  function renderInputField(field, value, onUpdate, idPrefix, mixed = false) {
    const id = `field-${idPrefix}-${field.key}`.replace(/[^a-zA-Z0-9_-]/g, "-");
    const copy = createSettingCopy(field.label, field.hint, id);

    if (field.type === "text" || field.type === "list") {
      const row = createElement("div", "setting-row setting-row--stack");
      const textValue =
        field.type === "list"
          ? Array.isArray(value)
            ? value.join("\n")
            : ""
          : String(value ?? "");
      const control = createElement("div", "setting-control");
      control.append(
        makePillTextarea({
          id,
          value: textValue,
          placeholder: mixed
            ? "多项不同"
            : field.type === "list"
              ? "每行填写一项"
              : "未填写",
          onInput: (nextValue) => {
            onUpdate(
              field.type === "list"
                ? nextValue
                    .split("\n")
                    .map((item) => item.trim())
                    .filter(Boolean)
                : nextValue,
            );
          },
        }).wrapper,
      );
      row.append(copy, control);
      return row;
    }

    const row = createElement("div", "setting-row setting-row--inline");
    if (field.type === "select") {
      const control = createElement(
        "div",
        "setting-control setting-control--select",
      );
      control.append(
        makePillSelect({
          id,
          options: field.options || [],
          value: String(value ?? ""),
          placeholder: mixed ? "多项不同" : "请选择",
          onChange: onUpdate,
        }).wrapper,
      );
      row.append(copy, control);
      return row;
    }

    const isNumber = field.type === "int" || field.type === "float";
    const control = createElement(
      "div",
      `setting-control ${
        isNumber ? "setting-control--number" : "setting-control--text"
      }`,
    );
    control.append(
      makePillInput({
        id,
        type: isNumber ? "number" : "text",
        value: String(value ?? ""),
        placeholder: mixed ? "多项不同" : "未填写",
        step: field.type === "int" ? "1" : field.type === "float" ? "any" : "",
        onInput: onUpdate,
      }).wrapper,
    );
    row.append(copy, control);
    return row;
  }

  function renderSecretField(field, draft, parser) {
    const id = `field-${parser.name}-${field.key}`.replace(
      /[^a-zA-Z0-9_-]/g,
      "-",
    );
    const row = createElement("div", "setting-row setting-row--stack");
    const head = createElement("div", "setting-row__head");
    const headActions = createElement("div", "setting-row__head-actions");
    const clearWrap = createElement("span", "reveal-inline");
    const clearBtn = createElement(
      "button",
      "text-button text-button--danger",
    );
    clearBtn.type = "button";
    clearWrap.append(clearBtn);
    headActions.append(clearWrap);
    head.append(createSettingCopy(field.label, field.hint, id), headActions);

    const control = createElement("div", "setting-control password-control");
    const pill = makePillInput({
      id,
      type: "password",
      value: String(draft.values[field.key] ?? ""),
      tall: true,
      onInput: (value) => {
        draft.values[field.key] = value;
        if (value && draft.clearedSecrets.has(field.key)) {
          draft.clearedSecrets.delete(field.key);
        }
        syncSecretMeta();
        patchParserRow(parser.name);
        refreshGlobalSaveState();
      },
    });

    function syncSecretMeta() {
      const isCleared = draft.clearedSecrets.has(field.key);
      const canClear =
        isCleared || Boolean(field.configured) || Boolean(draft.values[field.key]);
      pill.input.placeholder = isCleared
        ? "保存后将清除该凭证"
        : field.configured
          ? "已配置，可直接编辑"
          : "尚未配置，可直接输入凭证";
      clearBtn.textContent = isCleared ? "取消清除" : "清除";
      clearBtn.tabIndex = canClear ? 0 : -1;
      clearWrap.classList.toggle("is-visible", canClear);
      clearWrap.setAttribute("aria-hidden", canClear ? "false" : "true");
    }
    syncSecretMeta();
    state.secretMetaUpdaters.push(syncSecretMeta);

    const visibility = createElement("button", "icon-button");
    visibility.type = "button";
    visibility.setAttribute("aria-label", "显示凭证");
    visibility.innerHTML = ICONS.eye;
    visibility.addEventListener("click", () => {
      const visible = pill.input.type === "text";
      pill.input.type = visible ? "password" : "text";
      visibility.innerHTML = visible ? ICONS.eye : ICONS.eyeOff;
      visibility.setAttribute(
        "aria-label",
        visible ? "显示凭证" : "隐藏凭证",
      );
    });

    clearBtn.addEventListener("click", () => {
      if (draft.clearedSecrets.has(field.key)) {
        draft.clearedSecrets.delete(field.key);
        draft.values[field.key] = cloneValue(draft.baseValues[field.key]);
        pill.input.value = String(draft.values[field.key] ?? "");
      } else {
        draft.clearedSecrets.add(field.key);
        draft.values[field.key] = "";
        pill.input.value = "";
      }
      syncSecretMeta();
      patchParserRow(parser.name);
      refreshGlobalSaveState();
    });

    control.append(pill.wrapper, visibility);
    row.append(head, control);
    return row;
  }

  /* ========== Tab 3：黑白名单（支持字符串群聊 ID + 精准元素动效） ========== */
  function computeIdCounts(targets, listKey) {
    const counts = new Map();
    for (const parser of targets) {
      for (const targetId of parser[listKey]) {
        counts.set(targetId, (counts.get(targetId) || 0) + 1);
      }
    }
    return counts;
  }

  function createGroupChipNode(
    targetId,
    count,
    total,
    itemName,
    onSync,
    onRemove,
  ) {
    const isPartial = total > 1 && count < total;
    const chip = createElement(
      "span",
      `group-chip${isPartial ? " group-chip--partial" : ""}`,
    );
    chip.dataset.id = targetId;
    const labelText = isPartial ? `${targetId} (${count}/${total})` : targetId;
    chip.append(createElement("span", "js-chip-label", labelText));

    if (isPartial) {
      const syncBtn = createElement("button", "js-chip-sync");
      syncBtn.type = "button";
      syncBtn.setAttribute(
        "aria-label",
        `将${itemName} ${targetId} 补齐到全部已选解析器`,
      );
      syncBtn.title = "补齐到全部已选解析器";
      syncBtn.innerHTML = ICONS.plus;
      syncBtn.addEventListener("click", () => onSync(targetId));
      chip.append(syncBtn);
    }

    const removeBtn = createElement("button", "js-chip-remove");
    removeBtn.type = "button";
    removeBtn.setAttribute("aria-label", `移除${itemName} ${targetId}`);
    removeBtn.innerHTML = ICONS.close;
    removeBtn.addEventListener("click", () => onRemove(targetId));
    chip.append(removeBtn);
    return chip;
  }

  function createAccessSectionController(scope, kind, idPrefix) {
    const isPrivate = scope === "private";
    const isWhite = kind === "white";
    const listKey = isPrivate
      ? isWhite
        ? "private_whitelist"
        : "private_blacklist"
      : isWhite
        ? "whitelist"
        : "blacklist";
    const scopeLabel = isPrivate ? "私聊" : "群聊";
    const itemLabel = isPrivate ? "用户 ID" : "群聊 ID";

    const section = createElement("section", "field-section");
    const header = createElement(
      "header",
      "field-section__header group-section-head",
    );
    header.append(
      createElement("h2", "", `${scopeLabel}${isWhite ? "白名单" : "黑名单"}`),
    );

    const clearBtn = createElement(
      "button",
      "text-button text-button--danger",
      "清空",
    );
    clearBtn.type = "button";
    header.append(clearBtn);

    const row = createElement("div", "setting-row");
    const form = createElement("form", "group-add-row");
    const pill = makePillInput({
      id: `access-${idPrefix}-${scope}-${kind}`,
      type: "text",
      value: "",
      placeholder: `输入${itemLabel}`,
      inputMode: "text",
      ariaLabel: `添加到${scopeLabel}${isWhite ? "白" : "黑"}名单的${itemLabel}`,
      tall: true,
      onInput: () => {},
    });
    const addBtn = createElement("button", "filled-button", "添加");
    addBtn.type = "submit";
    form.append(pill.wrapper, addBtn);

    const chipList = createElement("div", "group-list");

    function animateRemoveChip(chip) {
      if (!chip || chip.classList.contains("is-leaving")) return;
      chip.style.maxWidth = `${chip.offsetWidth}px`;
      void chip.offsetWidth;
      chip.classList.add("is-leaving");
      chip.addEventListener("transitionend", () => chip.remove(), {
        once: true,
      });
      window.setTimeout(() => chip.remove(), 260);
    }

    function handleSync(targetId) {
      for (const parser of selectedParsers()) {
        if (!parser[listKey].includes(targetId)) {
          parser[listKey] = [...parser[listKey], targetId];
        }
        patchAccessRow(parser.name);
      }
      diffChips(true);
      syncAccessEmptyWarn();
      refreshGlobalSaveState();
    }

    function handleRemove(targetId) {
      for (const parser of selectedParsers()) {
        parser[listKey] = parser[listKey].filter((item) => item !== targetId);
        patchAccessRow(parser.name);
      }
      diffChips(true);
      syncAccessEmptyWarn();
      refreshGlobalSaveState();
    }

    function diffChips(animate) {
      const targets = selectedParsers();
      const counts = computeIdCounts(targets, listKey);
      const total = targets.length;
      const existing = new Map();
      for (const node of chipList.querySelectorAll(
        ".group-chip:not(.is-leaving)",
      )) {
        existing.set(node.dataset.id, node);
      }

      for (const [id, node] of existing.entries()) {
        if (!counts.has(id)) {
          if (animate) animateRemoveChip(node);
          else node.remove();
        }
      }

      for (const [id, count] of counts.entries()) {
        const isPartial = total > 1 && count < total;
        const existingNode = existing.get(id);
        if (existingNode) {
          existingNode.classList.toggle("group-chip--partial", isPartial);
          const labelEl = existingNode.querySelector(".js-chip-label");
          if (labelEl) {
            labelEl.textContent = isPartial ? `${id} (${count}/${total})` : id;
          }
          const syncBtn = existingNode.querySelector(".js-chip-sync");
          if (isPartial && !syncBtn) {
            const newSync = createElement("button", "js-chip-sync");
            newSync.type = "button";
            newSync.setAttribute(
              "aria-label",
              `将${itemLabel} ${id} 补齐到全部已选解析器`,
            );
            newSync.title = "补齐到全部已选解析器";
            newSync.innerHTML = ICONS.plus;
            newSync.addEventListener("click", () => handleSync(id));
            existingNode.insertBefore(
              newSync,
              existingNode.querySelector(".js-chip-remove"),
            );
          } else if (!isPartial && syncBtn) {
            syncBtn.remove();
          }
        } else {
          const chip = createGroupChipNode(
            id,
            count,
            total,
            itemLabel,
            handleSync,
            handleRemove,
          );
          if (animate) {
            chip.classList.add("is-entering");
            chip.addEventListener(
              "animationend",
              () => chip.classList.remove("is-entering"),
              { once: true },
            );
          }
          chipList.append(chip);
        }
      }

      clearBtn.disabled = counts.size === 0;
    }

    clearBtn.addEventListener("click", () => {
      for (const parser of selectedParsers()) {
        parser[listKey] = [];
        patchAccessRow(parser.name);
      }
      diffChips(true);
      syncAccessEmptyWarn();
      refreshGlobalSaveState();
    });

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const targetId = pill.input.value.trim();
      if (!targetId) {
        showSnackbar(
          isPrivate ? "请输入有效的用户 ID" : "请输入有效的群聊 ID",
        );
        pill.input.focus();
        return;
      }
      const targets = selectedParsers();
      if (targets.every((parser) => parser[listKey].includes(targetId))) {
        showSnackbar(`${targetId} 已在名单中`);
        return;
      }
      for (const parser of targets) {
        if (!parser[listKey].includes(targetId)) {
          parser[listKey] = [...parser[listKey], targetId];
        }
        patchAccessRow(parser.name);
      }
      pill.input.value = "";
      diffChips(true);
      syncAccessEmptyWarn();
      refreshGlobalSaveState();
      pill.input.focus();
    });

    row.append(
      form,
      chipList,
      createElement(
        "p",
        "field-support",
        isPrivate
          ? isWhite
            ? "填写用户 ID，可通过私聊命令 psr添加解析白名单{解析器} / psr删除解析白名单{解析器} 管理私聊用户"
            : "填写用户 ID，可通过私聊命令 psr添加解析黑名单{解析器} / psr删除解析黑名单{解析器} 管理私聊用户"
          : isWhite
            ? "填写群号或群聊 openid，可通过群聊命令 psr添加解析白名单{解析器} / psr删除解析白名单{解析器} 管理群聊"
            : "填写群号或群聊 openid，可通过群聊命令 psr添加解析黑名单{解析器} / psr删除解析黑名单{解析器} 管理群聊",
      ),
    );
    section.append(header, row);
    diffChips(false);

    return { section, diffChips };
  }

  function syncAccessEmptyWarn() {
    if (!state.accessWarnBanner) return;
    const targets = selectedParsers();
    if (targets.length !== 1) {
      state.accessWarnBanner.wrap.classList.remove("is-visible");
      return;
    }
    const parser = targets[0];
    const emptyGroupWhite =
      parser.whitelist_enabled && parser.whitelist.length === 0;
    const emptyPrivateWhite =
      parser.private_whitelist_enabled && parser.private_whitelist.length === 0;
    if (emptyGroupWhite && emptyPrivateWhite) {
      state.accessWarnBanner.text.textContent =
        "群聊和私聊白名单均已开启且为空，当前所有会话都会被拦截";
      state.accessWarnBanner.wrap.classList.add("is-visible");
    } else if (emptyGroupWhite) {
      state.accessWarnBanner.text.textContent =
        "群聊白名单已开启但为空，当前所有群聊都会被拦截";
      state.accessWarnBanner.wrap.classList.add("is-visible");
    } else if (emptyPrivateWhite) {
      state.accessWarnBanner.text.textContent =
        "私聊白名单已开启但为空，当前所有私聊都会被拦截";
      state.accessWarnBanner.wrap.classList.add("is-visible");
    } else {
      state.accessWarnBanner.wrap.classList.remove("is-visible");
    }
  }

  function syncAccessDetail(forceRebuild = false) {
    if (state.loadError) {
      state.accessDetailModeKey = "__error__";
      state.accessSectionControllers.clear();
      state.accessSelectedChipsEl = null;
      state.accessWarnBanner = null;
      refs.accessDetail.innerHTML = `<div class="empty-state"><p>${escapeHtml(state.loadError)}</p></div>`;
      return;
    }

    const targets = selectedParsers();
    const batch = targets.length >= 2;
    const modeKey =
      targets.length === 0
        ? "__empty__"
        : batch
          ? "__batch__"
          : `single:${targets[0].name}`;

    if (!forceRebuild && batch && state.accessDetailModeKey === "__batch__") {
      const sub = refs.accessDetail.querySelector(".js-access-subtitle");
      if (sub) {
        sub.textContent = `已选 ${targets.length} 个解析器 · 批量增删黑白名单`;
      }
      diffSelectedChips(state.accessSelectedChipsEl, targets);
      const groupSw = refs.accessDetail.querySelector("#access-sw-group");
      const privateSw = refs.accessDetail.querySelector("#access-sw-private");
      if (groupSw) {
        groupSw.checked = targets.every((p) => Boolean(p.whitelist_enabled));
      }
      if (privateSw) {
        privateSw.checked = targets.every((p) =>
          Boolean(p.private_whitelist_enabled),
        );
      }
      for (const ctrl of state.accessSectionControllers.values()) {
        ctrl.diffChips(true);
      }
      syncAccessEmptyWarn();
      return;
    }

    if (!forceRebuild && modeKey === state.accessDetailModeKey) return;
    state.accessDetailModeKey = modeKey;
    state.accessSectionControllers.clear();

    if (!targets.length) {
      state.accessSelectedChipsEl = null;
      state.accessWarnBanner = null;
      refs.accessDetail.innerHTML = `
        <div class="empty-state">
          <p>未选中任何解析器。<br/>点击左侧解析器编辑黑白名单，或勾选多个进行批量管理。</p>
        </div>`;
      return;
    }

    const headingTitle = batch ? "批量设置" : targets[0].display_name;
    const headingSubtitle = batch
      ? `已选 ${targets.length} 个解析器 · 批量增删黑白名单`
      : targets[0].name;
    const idPrefix = batch ? "batch" : targets[0].name;

    refs.accessDetail.innerHTML = `
      <div class="detail-shell is-entering">
        <header class="detail-header">
          <div class="detail-title-row">
            <button
              class="icon-button back-button"
              id="access-back"
              type="button"
              aria-label="返回解析器列表"
              title="返回"
            >
              ${ICONS.back}
            </button>
            <div class="detail-heading">
              <h1>${escapeHtml(headingTitle)}</h1>
              <p class="js-access-subtitle">${escapeHtml(headingSubtitle)}</p>
            </div>
          </div>
          <div class="access-warn-collapse" id="access-warn-wrap">
            <div>
              <div class="access-warn-pill">
                <span aria-hidden="true">⚠</span>
                <span id="access-warn-text"></span>
              </div>
            </div>
          </div>
        </header>
        <div class="detail-body"></div>
      </div>`;

    const shell = refs.accessDetail.querySelector(".detail-shell");
    shell?.addEventListener(
      "animationend",
      () => shell.classList.remove("is-entering"),
      { once: true },
    );
    refs.accessDetail
      .querySelector("#access-back")
      ?.addEventListener("click", () => {
        refs.accessLayout.classList.remove("is-detail-open");
      });

    state.accessWarnBanner = {
      wrap: refs.accessDetail.querySelector("#access-warn-wrap"),
      text: refs.accessDetail.querySelector("#access-warn-text"),
    };

    const body = refs.accessDetail.querySelector(".detail-body");
    if (batch) {
      const chips = createElement("div", "selected-chips");
      for (const parser of targets) {
        const chip = createElement("span", "selected-chip", parser.display_name);
        chip.dataset.name = parser.name;
        chips.append(chip);
      }
      state.accessSelectedChipsEl = chips;
      body.append(chips);
    } else {
      state.accessSelectedChipsEl = null;
    }

    function createAccessSwitchSection(scope) {
      const isPrivate = scope === "private";
      const flagKey = isPrivate
        ? "private_whitelist_enabled"
        : "whitelist_enabled";
      const title = isPrivate ? "启用私聊白名单" : "启用群聊白名单";
      const hint = isPrivate
        ? "开启后为白名单模式，仅白名单内的私聊用户可用；关闭后为黑名单模式，屏蔽黑名单内的私聊用户（黑名单为空则全部放行）。"
        : "开启后为白名单模式，仅白名单内的群聊可用；关闭后为黑名单模式，屏蔽黑名单内的群聊（黑名单为空则全部放行）。";
      const section = createElement("section", "field-section");
      const row = createElement("div", "setting-row setting-row--switch");
      const copy = createElement("div", "setting-copy");
      const label = createElement("label", "setting-label", title);
      label.htmlFor = `access-sw-${scope}`;
      copy.append(label, createElement("p", "setting-hint", hint));
      const control = createSwitch(
        targets.every((parser) => Boolean(parser[flagKey])),
        (checked) => {
          for (const parser of selectedParsers()) {
            parser[flagKey] = Boolean(checked);
            patchAccessRow(parser.name);
          }
          syncAccessEmptyWarn();
          refreshGlobalSaveState();
        },
        title,
      );
      control.input.id = `access-sw-${scope}`;
      row.append(copy, control.wrapper);
      section.append(row);
      return section;
    }

    const groupWhite = createAccessSectionController("group", "white", idPrefix);
    const groupBlack = createAccessSectionController("group", "black", idPrefix);
    const privateWhite = createAccessSectionController(
      "private",
      "white",
      idPrefix,
    );
    const privateBlack = createAccessSectionController(
      "private",
      "black",
      idPrefix,
    );
    state.accessSectionControllers.set("group-white", groupWhite);
    state.accessSectionControllers.set("group-black", groupBlack);
    state.accessSectionControllers.set("private-white", privateWhite);
    state.accessSectionControllers.set("private-black", privateBlack);

    body.append(
      createAccessSwitchSection("group"),
      groupWhite.section,
      groupBlack.section,
      createAccessSwitchSection("private"),
      privateWhite.section,
      privateBlack.section,
    );

    syncAccessEmptyWarn();
  }

  /* ========== 保存与撤销 ========== */
  function readNumber(field, value) {
    const parsed =
      field.type === "int" ? Number(value) : Number.parseFloat(value);
    if (
      !Number.isFinite(parsed) ||
      (field.type === "int" && !Number.isInteger(parsed))
    ) {
      throw new Error(`「${field.label}」需要填写有效数字`);
    }
    return parsed;
  }

  function buildPayload(parser, draft) {
    const values = {};
    for (const field of parser.fields) {
      const value = draft.values[field.key];
      if (field.type === "int" || field.type === "float") {
        values[field.key] = readNumber(field, value);
      } else if (field.type === "bool") {
        values[field.key] = Boolean(value);
      } else if (field.type === "list") {
        values[field.key] = Array.isArray(value) ? value : [];
      } else {
        values[field.key] = String(value ?? "");
      }
    }
    return { enabled: draft.enabled, values };
  }

  function discardAllDrafts() {
    for (const parser of state.parsers) {
      state.drafts.set(parser.name, createDraft(parser));
      parser.whitelist_enabled = Boolean(parser.base_whitelist_enabled);
      parser.whitelist = [...parser.base_whitelist];
      parser.blacklist = [...parser.base_blacklist];
      parser.private_whitelist_enabled = Boolean(
        parser.base_private_whitelist_enabled,
      );
      parser.private_whitelist = [...parser.base_private_whitelist];
      parser.private_blacklist = [...parser.base_private_blacklist];
      patchParserRow(parser.name);
      patchAccessRow(parser.name);
    }
    flipReorderParserList(computeSortedParserNames());
    syncParserDetail(true);
    syncAccessDetail(true);
    refreshGlobalSaveState();
    showSnackbar("已撤销全部未保存的更改");
  }

  async function saveAllDrafts() {
    if (state.saving) return;
    const dirty = dirtyEntries();
    const dirtyAccess = dirtyAccessEntries();
    if (!dirty.length && !dirtyAccess.length) return;
    let payloads;
    let accessPayloads;
    try {
      payloads = dirty.map(({ parser, draft }) => ({
        name: parser.name,
        ...buildPayload(parser, draft),
      }));
      accessPayloads = dirtyAccess.map((parser) => ({
        name: parser.name,
        whitelist_enabled: Boolean(parser.whitelist_enabled),
        whitelist: parser.whitelist,
        blacklist: parser.blacklist,
        private_whitelist_enabled: Boolean(parser.private_whitelist_enabled),
        private_whitelist: parser.private_whitelist,
        private_blacklist: parser.private_blacklist,
      }));
    } catch (error) {
      showSnackbar(error.message);
      return;
    }

    const hasToggle = dirty.some(
      ({ parser, draft }) => Boolean(parser.enabled) !== Boolean(draft.enabled),
    );

    state.saving = true;
    refreshGlobalSaveState();
    try {
      const response = payloads.length
        ? await apiPost("parsers", { parsers: payloads })
        : null;
      if (accessPayloads.length) {
        await apiPost("access-lists", { parsers: accessPayloads });
      }
      for (const { parser, draft } of dirty) {
        parser.enabled = draft.enabled;
        for (const field of parser.fields) {
          if (field.key in draft.values) {
            parser.values[field.key] = cloneValue(draft.values[field.key]);
            if (field.secret) {
              field.configured = Boolean(parser.values[field.key]);
            }
          }
          draft.clearedSecrets.delete(field.key);
        }
        draft.baseEnabled = draft.enabled;
        draft.baseValues = cloneValues(draft.values);
        patchParserRow(parser.name);
      }
      for (const parser of dirtyAccess) {
        parser.base_whitelist_enabled = Boolean(parser.whitelist_enabled);
        parser.base_whitelist = [...parser.whitelist];
        parser.base_blacklist = [...parser.blacklist];
        parser.base_private_whitelist_enabled = Boolean(
          parser.private_whitelist_enabled,
        );
        parser.base_private_whitelist = [...parser.private_whitelist];
        parser.base_private_blacklist = [...parser.private_blacklist];
        patchAccessRow(parser.name);
      }
      state.saving = false;
      for (const updateMeta of state.secretMetaUpdaters) {
        updateMeta();
      }
      flipReorderParserList(computeSortedParserNames());
      refreshGlobalSaveState();
      if (hasToggle || response?.reload_required) {
        showSnackbar(
          `${dirty.length} 个平台的配置已保存。已变更解析器启停状态，请重载插件以完全生效`,
          4500,
        );
      } else {
        showSnackbar("设置已保存");
      }
    } catch (error) {
      state.saving = false;
      refreshGlobalSaveState();
      showSnackbar(`保存失败：${error.message || "未知错误"}`);
    }
  }

  /* ========== Tab 2：皮肤包 ========== */
  function renderSkins(data) {
    refs.skinList.replaceChildren();
    const skins = data?.skins || [];
    for (const skin of skins) {
      const isBroken = Boolean(skin.broken);
      const item = createElement(
        "button",
        isBroken ? "skin-item is-broken" : "skin-item",
      );
      item.type = "button";
      item.setAttribute("role", "radio");
      item.setAttribute(
        "aria-checked",
        !isBroken && skin.name === data.current ? "true" : "false",
      );
      if (isBroken) {
        item.disabled = true;
        item.setAttribute("aria-disabled", "true");
      }
      item.dataset.name = skin.name;
      const copy = createElement("span", "skin-copy");
      const meta = createElement("span", "skin-meta");
      const source = skin.source === "thirdparty" ? "第三方" : "内置";
      meta.append(
        createElement("span", `skin-source skin-source--${skin.source}`, source),
      );
      if (isBroken) {
        meta.append(
          createElement("span", "skin-status skin-status--broken", "已损坏"),
        );
      } else {
        meta.append(
          createElement(
            "span",
            "",
            skin.version ? `v${skin.version}` : "未声明版本",
          ),
        );
      }
      copy.append(createElement("strong", "", skin.display_name), meta);
      item.append(copy, createElement("span", "radio-indicator"));
      if (!isBroken) {
        item.addEventListener("click", () => selectSkin(skin.name));
      }
      refs.skinList.append(item);
    }
    refs.skinMessage.textContent = data?.message || "未发现可用皮肤包。";
  }

  async function selectSkin(name) {
    if (name === skinData.current) return;
    if (!skinData.editable) {
      showSnackbar("当前版本暂不支持切换皮肤");
      return;
    }
    const skin = skinData.skins.find((item) => item.name === name);
    if (!skin || skin.broken) return;
    if (skin?.source === "thirdparty") {
      const confirmed = await showConfirmDialog({
        title: "启用第三方皮肤包？",
        message:
          "第三方皮肤包包含受信任的模板和 Python 代码，确认切换并启用？",
        confirmLabel: "切换并启用",
      });
      if (!confirmed) return;
    }
    try {
      await apiPost("skin", {
        name,
        confirmed: skin?.source === "thirdparty",
      });
      skinData = { ...skinData, current: name };
      for (const node of refs.skinList.querySelectorAll(".skin-item")) {
        node.setAttribute(
          "aria-checked",
          node.dataset.name === name ? "true" : "false",
        );
      }
      refs.skinMessage.textContent = `当前使用 ${
        skinData.skins.find((item) => item.name === name)?.display_name || name
      }。`;
      showSnackbar("皮肤已切换");
    } catch (error) {
      showSnackbar(`切换失败：${error.message || "未知错误"}`);
    }
  }

  async function loadSkins() {
    try {
      skinData = await apiGet("skins");
      renderSkins(skinData);
    } catch (error) {
      refs.skinMessage.textContent = `读取失败：${error.message || "未知错误"}`;
    }
  }

  async function loadParsers() {
    state.loadError = "";
    refs.parserList.innerHTML = `
      <div class="list-skeleton" aria-hidden="true">
        <span></span><span></span><span></span>
      </div>`;
    refs.accessParserList.innerHTML = `
      <div class="list-skeleton" aria-hidden="true">
        <span></span><span></span><span></span>
      </div>`;
    refs.parserDetail.setAttribute("aria-busy", "true");
    refs.parserDetail.innerHTML = `
      <div class="detail-skeleton" aria-hidden="true">
        <span></span><span></span><span></span>
      </div>`;

    try {
      const data = await apiGet("parsers");
      state.parsers = Array.isArray(data?.parsers) ? data.parsers : [];
      state.drafts.clear();
      for (const parser of state.parsers) {
        parser.whitelist_enabled = Boolean(parser.whitelist_enabled);
        parser.whitelist = normalizeAccessIds(parser.whitelist);
        parser.blacklist = normalizeAccessIds(parser.blacklist);
        parser.private_whitelist_enabled = Boolean(
          parser.private_whitelist_enabled,
        );
        parser.private_whitelist = normalizeAccessIds(parser.private_whitelist);
        parser.private_blacklist = normalizeAccessIds(parser.private_blacklist);
        parser.base_whitelist_enabled = parser.whitelist_enabled;
        parser.base_whitelist = [...parser.whitelist];
        parser.base_blacklist = [...parser.blacklist];
        parser.base_private_whitelist_enabled = parser.private_whitelist_enabled;
        parser.base_private_whitelist = [...parser.private_whitelist];
        parser.base_private_blacklist = [...parser.private_blacklist];
        state.drafts.set(parser.name, createDraft(parser));
      }
      state.parserOrder = computeSortedParserNames();
      state.accessOrder = computeAccessOrderNames();
      state.selectedNames.clear();
      if (state.parserOrder.length) {
        state.selectedNames.add(state.parserOrder[0]);
      }
      state.detailModeKey = "";
      state.accessDetailModeKey = "";

      buildInitialParserList();
      buildInitialAccessList();
      syncAllSelectionUI();
      syncParserDetail(true);
      syncAccessDetail(true);
    } catch (error) {
      state.parsers = [];
      state.parserOrder = [];
      state.accessOrder = [];
      state.selectedNames.clear();
      state.drafts.clear();
      state.loadError = `无法读取解析器配置：${error.message || "未知错误"}`;
      buildInitialParserList();
      buildInitialAccessList();
      syncAllSelectionUI();
      syncParserDetail(true);
      syncAccessDetail(true);
    }
    refreshGlobalSaveState();
  }

  function bindTabs() {
    for (const tab of refs.tabs) {
      tab.addEventListener("click", () => setActiveTab(tab.dataset.tab));
    }
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(() => updateTabIndicator(true)).observe(
        refs.primaryTabs,
      );
    }
    window.addEventListener("hashchange", () => {
      setActiveTab(window.location.hash.slice(1), false);
    });
    setActiveTab(window.location.hash.slice(1));
    refs.saveAll.addEventListener("click", saveAllDrafts);
    refs.discardAll.addEventListener("click", discardAllDrafts);
  }

  function bindEvents() {
    refs.parserSearch.addEventListener("input", () => {
      state.query = refs.parserSearch.value;
      applyListFilter("parsers");
    });
    refs.accessSearch.addEventListener("input", () => {
      state.accessQuery = refs.accessSearch.value;
      applyListFilter("access");
    });
    refs.parserSelectAll.addEventListener("click", () => {
      toggleSelectAllVisible(state.parserOrder, state.query);
    });
    refs.accessSelectAll.addEventListener("click", () => {
      toggleSelectAllVisible(state.accessOrder, state.accessQuery);
    });
    refs.parserFloatClear.addEventListener("click", clearAllSelected);
    refs.accessFloatClear.addEventListener("click", clearAllSelected);
    refs.parserOpenBatch.addEventListener("click", () => {
      if (!isBatchMode()) return;
      refs.layout.classList.add("is-detail-open");
      refs.parserDetail.scrollTop = 0;
    });
    refs.accessOpenBatch.addEventListener("click", () => {
      if (!isBatchMode()) return;
      refs.accessLayout.classList.add("is-detail-open");
      refs.accessDetail.scrollTop = 0;
    });
    document.addEventListener("click", (event) => {
      for (const openSelect of document.querySelectorAll(
        ".pill-select.is-open",
      )) {
        if (!openSelect.contains(event.target)) {
          openSelect.dispatchEvent(new CustomEvent("close-select"));
        }
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        for (const openSelect of document.querySelectorAll(
          ".pill-select.is-open",
        )) {
          openSelect.dispatchEvent(new CustomEvent("close-select"));
        }
      }
    });
  }

  async function start() {
    bindTabs();
    bindEvents();
    bindConfirmDialog();

    if (window.GsHubPlugin) {
      await window.GsHubPlugin.ready;
      if (window.GsHubPlugin.onTheme) {
        window.GsHubPlugin.onTheme((theme) => {
          if (theme && theme.mode) {
            document.documentElement.dataset.theme = theme.mode;
          }
        });
      }
      if (window.GsHubPlugin.theme) {
        document.documentElement.dataset.theme = window.GsHubPlugin.theme;
      }
    }

    await Promise.all([loadParsers(), loadSkins()]);
    refreshGlobalSaveState();
    window.requestAnimationFrame(() => updateTabIndicator(true));
  }

  start();
})();
