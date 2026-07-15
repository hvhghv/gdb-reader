const state = {
  activeTab: "disasm",
  activeRightTab: "symbols",
  toastTimer: null,
  disasmLines: [],
  disasmFirstAddress: "",
  disasmLastAddress: "",
  disasmLoading: false,
  symbols: [],
  symbolLines: [],
  selectedSymbolAddress: "",
  selectedSymbolName: "",
  symbolsTruncated: false,
  resize: null,
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function formObject(form) {
  const data = new FormData(form);
  const value = {};
  for (const [key, entry] of data.entries()) {
    value[key] = entry;
  }
  for (const input of form.querySelectorAll("input[type='checkbox']")) {
    value[input.name] = input.checked;
  }
  return value;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error || `${response.status} ${response.statusText}`);
  }
  return payload;
}

function showToast(message, type = "info") {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `show ${type}`;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    toast.className = "";
  }, 3600);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function html(value) {
  return { __html: String(value ?? "") };
}

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

function saveConnectForm() {
  localStorage.setItem("gdb-reader-connect", JSON.stringify(formObject($("#connectForm"))));
}

function restoreConnectForm() {
  const raw = localStorage.getItem("gdb-reader-connect");
  if (!raw) return;
  try {
    const saved = JSON.parse(raw);
    const form = $("#connectForm");
    for (const [key, value] of Object.entries(saved)) {
      const input = form.elements[key];
      if (input) input.value = value;
    }
  } catch {
    localStorage.removeItem("gdb-reader-connect");
  }
}

function saveDecompilerForm() {
  localStorage.setItem("gdb-reader-decompiler", JSON.stringify(formObject($("#decompilerForm"))));
}

function restoreDecompilerForm() {
  const raw = localStorage.getItem("gdb-reader-decompiler");
  if (!raw) return;
  try {
    const saved = JSON.parse(raw);
    const form = $("#decompilerForm");
    for (const [key, value] of Object.entries(saved)) {
      const input = form.elements[key];
      if (input) input.value = value;
    }
  } catch {
    localStorage.removeItem("gdb-reader-decompiler");
  }
}

function initResizableLayout() {
  const saved = loadSavedLayout();
  for (const [name, value] of Object.entries(saved.sizes)) {
    document.documentElement.style.setProperty(name, `${value}px`);
  }
  applyPaneState(saved.panes);

  $$(".resize-handle").forEach((handle) => {
    handle.addEventListener("pointerdown", startResize);
  });
  $$(".pane-toggle").forEach((button) => {
    button.addEventListener("click", () => togglePane(button.dataset.togglePane));
  });
  $$(".pane-restore").forEach((button) => {
    button.addEventListener("click", () => restorePane(button.dataset.restorePane));
  });
  window.addEventListener("pointermove", updateResize);
  window.addEventListener("pointerup", stopResize);
  window.addEventListener("pointercancel", stopResize);
  updatePaneToggleButtons();
}

function loadSavedLayout() {
  try {
    const saved = JSON.parse(localStorage.getItem("gdb-reader-layout") || "{}");
    return {
      sizes: {
        "--left-pane-width": clamp(Number(saved.leftPaneWidth) || 330, 220, 720),
        "--right-pane-width": clamp(Number(saved.rightPaneWidth) || 360, 260, 760),
        "--event-pane-height": clamp(Number(saved.eventPaneHeight) || 230, 120, 700),
      },
      panes: {
        left: Boolean(saved.leftCollapsed),
        right: Boolean(saved.rightCollapsed),
        bottom: Boolean(saved.bottomCollapsed),
      },
    };
  } catch {
    localStorage.removeItem("gdb-reader-layout");
    return {
      sizes: {},
      panes: {},
    };
  }
}

function saveLayout() {
  const rootStyle = getComputedStyle(document.documentElement);
  const layout = $(".layout");
  localStorage.setItem(
    "gdb-reader-layout",
    JSON.stringify({
      leftPaneWidth: parseInt(rootStyle.getPropertyValue("--left-pane-width"), 10),
      rightPaneWidth: parseInt(rootStyle.getPropertyValue("--right-pane-width"), 10),
      eventPaneHeight: parseInt(rootStyle.getPropertyValue("--event-pane-height"), 10),
      leftCollapsed: layout.classList.contains("left-collapsed"),
      rightCollapsed: layout.classList.contains("right-collapsed"),
      bottomCollapsed: layout.classList.contains("bottom-collapsed"),
    }),
  );
}

function applyPaneState(panes = {}) {
  const layout = $(".layout");
  layout.classList.toggle("left-collapsed", Boolean(panes.left));
  layout.classList.toggle("right-collapsed", Boolean(panes.right));
  layout.classList.toggle("bottom-collapsed", Boolean(panes.bottom));
}

function togglePane(pane) {
  const layout = $(".layout");
  const className = `${pane}-collapsed`;
  layout.classList.toggle(className);
  updatePaneToggleButtons();
  saveLayout();
}

function restorePane(pane) {
  const layout = $(".layout");
  layout.classList.remove(`${pane}-collapsed`);
  updatePaneToggleButtons();
  saveLayout();
}

function updatePaneToggleButtons() {
  const layout = $(".layout");
  $$(".pane-toggle").forEach((button) => {
    const pane = button.dataset.togglePane;
    const collapsed = layout.classList.contains(`${pane}-collapsed`);
    button.classList.toggle("collapsed", collapsed);
    button.setAttribute("aria-pressed", String(!collapsed));
    button.textContent = `${collapsed ? "展开" : "收起"}${paneLabel(pane)}`;
  });
}

function paneLabel(pane) {
  if (pane === "left") return "左栏";
  if (pane === "right") return "右栏";
  return "底栏";
}

function startResize(event) {
  if (window.matchMedia("(max-width: 1020px)").matches) return;
  const kind = event.currentTarget.dataset.resize;
  const layout = $(".layout");
  if (
    (kind === "left" && layout.classList.contains("left-collapsed")) ||
    (kind === "right" && layout.classList.contains("right-collapsed")) ||
    (kind === "middle" && layout.classList.contains("bottom-collapsed"))
  ) {
    return;
  }
  const workspace = $(".workspace");
  const side = $(".side");
  const symbolRail = $(".symbol-rail");
  const eventPanel = $(".event-panel");
  const tabs = $(".tabs");
  const layoutStyle = getComputedStyle(layout);
  const handleSize = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--resize-handle-size")) || 12;
  const horizontalSpace =
    layout.clientWidth -
    parseFloat(layoutStyle.paddingLeft) -
    parseFloat(layoutStyle.paddingRight) -
    handleSize * 2;

  state.resize = {
    kind,
    startX: event.clientX,
    startY: event.clientY,
    startLeft: side.getBoundingClientRect().width,
    startRight: symbolRail.getBoundingClientRect().width,
    startEvent: eventPanel.getBoundingClientRect().height,
    horizontalSpace,
    workspaceHeight: workspace.clientHeight,
    tabsHeight: tabs.getBoundingClientRect().height + 8,
    handleSize,
  };
  event.currentTarget.setPointerCapture?.(event.pointerId);
  document.body.classList.add("resizing");
  document.body.style.cursor = kind === "middle" ? "row-resize" : "col-resize";
  event.preventDefault();
}

function updateResize(event) {
  if (!state.resize) return;
  const resize = state.resize;
  const root = document.documentElement;
  if (resize.kind === "left") {
    const maxLeft = resize.horizontalSpace - 360 - resize.startRight;
    const width = clamp(resize.startLeft + event.clientX - resize.startX, 220, Math.max(220, maxLeft));
    root.style.setProperty("--left-pane-width", `${Math.round(width)}px`);
  } else if (resize.kind === "right") {
    const maxRight = resize.horizontalSpace - 360 - resize.startLeft;
    const width = clamp(resize.startRight - (event.clientX - resize.startX), 260, Math.max(260, maxRight));
    root.style.setProperty("--right-pane-width", `${Math.round(width)}px`);
  } else if (resize.kind === "middle") {
    const maxEvent = resize.workspaceHeight - resize.tabsHeight - resize.handleSize - 160;
    const height = clamp(resize.startEvent - (event.clientY - resize.startY), 120, Math.max(120, maxEvent));
    root.style.setProperty("--event-pane-height", `${Math.round(height)}px`);
  }
  event.preventDefault();
}

function stopResize() {
  if (!state.resize) return;
  state.resize = null;
  document.body.classList.remove("resizing");
  document.body.style.cursor = "";
  saveLayout();
}

async function refreshSession() {
  const session = await api("/api/session");
  const status = $("#sessionState");
  if (session.active) {
    const target = session.config?.target || "本地 GDB";
    status.textContent = `已连接 ${target}`;
    status.style.color = "#126c67";
  } else {
    const missingGdb = session.tooling && !session.tooling.gdb_available;
    status.textContent = session.last_error
      ? `未连接: ${session.last_error}`
      : missingGdb
        ? "未连接: 未找到 gdb.exe"
        : "未连接";
    status.style.color = "";
  }
}

async function refreshToolingHint() {
  const gdbPath = $("#connectForm").elements.gdb_path.value || "gdb";
  const tooling = await api(`/api/tooling?gdb_path=${encodeURIComponent(gdbPath)}`);
  if (tooling.gdb_available && tooling.resolved_gdb && tooling.requested_gdb === "gdb") {
    $("#connectForm").elements.gdb_path.value = tooling.resolved_gdb;
    return;
  }
  if (!tooling.gdb_available && tooling.requested_gdb === "gdb" && tooling.gdb_candidates?.length) {
    $("#connectForm").elements.gdb_path.value = tooling.gdb_candidates[0];
    showToast(`已自动选择候选 GDB: ${tooling.gdb_candidates[0]}`);
    return;
  }
  if (!tooling.gdb_available) {
    showToast("未找到 gdb.exe，请安装 GDB 或在 GDB 输入框填写完整路径", "error");
  }
}

async function checkForUpdates() {
  const button = $("#updateCheckBtn");
  button.disabled = true;
  const previousText = button.textContent;
  button.textContent = "检查中";
  try {
    const data = await api("/api/update/check?repo=hvhghv/gdb-reader");
    if (data.error) {
      const noRelease = data.error === "No GitHub Releases found.";
      showToast(noRelease ? "未发现 GitHub Release 发布版本" : `检查更新失败: ${data.error}`, noRelease ? "info" : "error");
      return;
    }
    const latest = data.latest || {};
    const current = data.current_version || "unknown";
    if (!data.update_available) {
      showToast(`当前已是最新版本: ${current}`);
      return;
    }
    const version = latest.tag_name || latest.version || "新版本";
    const openRelease = confirm(`发现 ${version}，是否打开 GitHub Release 页面？`);
    if (openRelease && latest.html_url) {
      window.open(latest.html_url, "_blank", "noopener");
    }
  } finally {
    button.disabled = false;
    button.textContent = previousText;
  }
}

async function connect(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = formObject(form);
  payload.init_commands = "";
  saveConnectForm();
  await api("/api/session/connect", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  showToast("已连接 GDB");
  await refreshAll();
}

async function disconnect() {
  await api("/api/session/disconnect", { method: "POST", body: "{}" });
  showToast("已断开");
  await refreshSession();
}

async function runControl(action) {
  const result = await api("/api/control", {
    method: "POST",
    body: JSON.stringify({ action }),
  });
  showToast(result.class ? `GDB: ${result.class}` : "命令已发送");
  setTimeout(refreshAll, 300);
}

function shortcutControlAction(event) {
  if (event.altKey || event.metaKey || event.repeat) return "";
  const key = event.key;
  if (event.ctrlKey) {
    if (!event.shiftKey && key === "F7") return "stepi";
    if (!event.shiftKey && key === "F8") return "nexti";
    return "";
  }
  if (key === "F5") return event.shiftKey ? "interrupt" : "continue";
  if (event.shiftKey && key === "F11") return "finish";
  if (event.shiftKey) return "";
  if (key === "F7") return "step";
  if (key === "F8") return "next";
  if (key === "F10") return "next";
  if (key === "F11") return "step";
  return "";
}

function handleGlobalShortcut(event) {
  const action = shortcutControlAction(event);
  if (!action) return;
  event.preventDefault();
  event.stopPropagation();
  runControl(action).catch((error) => showToast(error.message, "error"));
}

async function loadDisasm(event) {
  if (event) event.preventDefault();
  const { address, count } = formObject($("#disasmForm"));
  const data = await fetchDisasm(address, count, "forward");
  renderDisasm(data, "replace");
}

async function fetchDisasm(address, count, direction = "forward") {
  const url =
    `/api/disassemble?address=${encodeURIComponent(address || "$pc")}` +
    `&count=${encodeURIComponent(count || 32)}` +
    `&direction=${encodeURIComponent(direction)}`;
  return api(url);
}

function renderDisasm(data, mode = "replace") {
  const output = $("#disasmOutput");
  const incoming = (data.lines || []).map((line) => ({
    line,
    address: extractInstructionAddress(line),
  }));

  if (mode === "append") {
    const known = new Set(state.disasmLines.map((entry) => entry.address).filter(Boolean));
    state.disasmLines = state.disasmLines.concat(incoming.filter((entry) => !entry.address || !known.has(entry.address)));
    trimDisasmWindow("start");
  } else if (mode === "prepend") {
    const previousHeight = output.scrollHeight;
    const known = new Set(state.disasmLines.map((entry) => entry.address).filter(Boolean));
    state.disasmLines = incoming.filter((entry) => !entry.address || !known.has(entry.address)).concat(state.disasmLines);
    trimDisasmWindow("end");
    paintDisasm();
    output.scrollTop += output.scrollHeight - previousHeight;
    return;
  } else {
    state.disasmLines = incoming;
  }
  paintDisasm();
  if (mode === "replace") {
    output.scrollTop = 0;
  }
}

function paintDisasm() {
  const output = $("#disasmOutput");
  updateDisasmBounds();
  output.textContent = state.disasmLines.length ? state.disasmLines.map((entry) => entry.line).join("\n") : "(无输出)";
}

function updateDisasmBounds() {
  const withAddress = state.disasmLines.filter((entry) => entry.address);
  state.disasmFirstAddress = withAddress[0]?.address || "";
  state.disasmLastAddress = withAddress[withAddress.length - 1]?.address || "";
}

function extractInstructionAddress(line) {
  const match = String(line || "").match(/0x[0-9a-fA-F]+/);
  return match ? match[0] : "";
}

function trimDisasmWindow(edge) {
  const maxLines = 1200;
  if (state.disasmLines.length <= maxLines) return;
  if (edge === "start") {
    state.disasmLines = state.disasmLines.slice(state.disasmLines.length - maxLines);
  } else {
    state.disasmLines = state.disasmLines.slice(0, maxLines);
  }
}

async function handleDisasmWheel(event) {
  const output = event.currentTarget;
  const atTop = output.scrollTop <= 4;
  const atBottom = output.scrollTop + output.clientHeight >= output.scrollHeight - 4;
  if (state.disasmLoading) return;
  if (event.deltaY > 0 && atBottom && state.disasmLastAddress) {
    event.preventDefault();
    await extendDisasm("append");
  } else if (event.deltaY < 0 && atTop && state.disasmFirstAddress) {
    event.preventDefault();
    await extendDisasm("prepend");
  }
}

async function extendDisasm(mode) {
  state.disasmLoading = true;
  try {
    const { count } = formObject($("#disasmForm"));
    const address = mode === "prepend" ? state.disasmFirstAddress : state.disasmLastAddress;
    const direction = mode === "prepend" ? "backward" : "forward";
    const data = await fetchDisasm(address, count, direction);
    renderDisasm(data, mode);
  } finally {
    state.disasmLoading = false;
  }
}

async function loadMemory(event) {
  if (event) event.preventDefault();
  const { address, count } = formObject($("#memoryForm"));
  const data = await api(`/api/memory?address=${encodeURIComponent(address)}&count=${encodeURIComponent(count)}`);
  const output = $("#memoryOutput");
  if (!data.rows.length) {
    output.innerHTML = '<span class="muted">无内存数据</span>';
    return;
  }
  output.innerHTML = data.rows
    .map(
      (row) => `
        <div class="memory-row">
          <span class="memory-address">${escapeHtml(row.address)}</span>
          <span>${escapeHtml(row.bytes.join(" "))}</span>
          <span class="memory-ascii">${escapeHtml(row.ascii)}</span>
        </div>
      `,
    )
    .join("");
}

async function loadRegisters() {
  const data = await api("/api/registers");
  $("#registerOutput").innerHTML = table(
    ["编号", "名称", "值"],
    data.registers.map((reg) => [reg.number, reg.name, html(`<span class="mono">${escapeHtml(reg.value)}</span>`)]),
  );
}

async function loadSymbols(event) {
  if (event) event.preventDefault();
  const { kind, query, limit } = formObject($("#symbolsForm"));
  const url = `/api/symbols?kind=${encodeURIComponent(kind)}&query=${encodeURIComponent(query)}&limit=${encodeURIComponent(limit)}`;
  const data = await api(url);
  state.symbols = data.symbols || [];
  state.symbolLines = data.lines || [];
  state.symbolsTruncated = Boolean(data.truncated);
  renderSymbols();
}

async function loadPseudoC() {
  const address = state.selectedSymbolAddress;
  const name = state.selectedSymbolName;
  if (!address && !name) {
    showToast("请先选中右侧符号表中的函数", "error");
    return;
  }
  const settings = formObject($("#decompilerForm"));
  saveDecompilerForm();
  $("#pseudoMeta").textContent = name ? `${name} @ ${address}` : address;
  $("#pseudoOutput").textContent = "反编译中...";
  const url =
    `/api/decompile?address=${encodeURIComponent(address)}` +
    `&name=${encodeURIComponent(name)}` +
    "&count=256" +
    `&tool=${encodeURIComponent(settings.tool || "auto")}` +
    `&tool_path=${encodeURIComponent(settings.tool_path || "")}` +
    `&timeout=${encodeURIComponent(settings.timeout || 90)}`;
  const data = await api(url);
  $("#pseudoOutput").textContent = data.pseudo_c || "(无输出)";
  const decompiler = data.decompiler || {};
  const source = String(data.source || "").startsWith("external")
    ? `外部 ${decompiler.tool || data.source}`
    : data.source === "function"
      ? "内部函数反汇编"
      : "内部线性反汇编";
  const countText = data.instructions?.length ? ` · ${data.instructions.length} 条指令` : "";
  const fallbackText = decompiler.external_error ? " · 外部失败，已使用内部兜底" : "";
  $("#pseudoMeta").textContent = `${name || address} · ${source}${countText}${fallbackText}`;
  if (decompiler.external_error) {
    showToast(`外部反编译失败，已使用内部兜底: ${decompiler.external_error}`, "error");
  }
}

function clearPseudoC() {
  $("#pseudoOutput").textContent = "";
  updatePseudoMeta();
}

async function loadStack() {
  const data = await api("/api/stack");
  $("#stackOutput").innerHTML = table(
    ["层级", "函数", "地址", "位置"],
    data.frames.map((frame) => [
      frame.level ?? "",
      frame.func ?? "",
      html(`<span class="mono">${escapeHtml(frame.addr ?? "")}</span>`),
      frame.fullname || [frame.file, frame.line].filter(Boolean).join(":"),
    ]),
  );
}

async function runCommand(event) {
  event.preventDefault();
  const payload = formObject($("#commandForm"));
  const data = await api("/api/command", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  $("#commandOutput").textContent =
    data.console || JSON.stringify({ class: data.class, payload: data.payload }, null, 2);
  await refreshEvents();
}

async function refreshBreakpoints() {
  const data = await api("/api/breakpoints");
  const target = $("#breakpointList");
  if (!data.breakpoints.length) {
    target.innerHTML = '<div class="breakpoint-item muted">暂无断点</div>';
    return;
  }
  target.innerHTML = data.breakpoints.map(renderBreakpoint).join("");
}

function renderBreakpoint(bp) {
  const number = bp.number || bp["number"] || "";
  const enabled = bp.enabled === "y" || bp.enabled === true;
  const where = bp["original-location"] || bp.what || bp.func || bp.addr || "";
  const condition = bp.cond ? ` 条件: ${bp.cond}` : "";
  return `
    <div class="breakpoint-item">
      <div class="breakpoint-title">
        <span>#${escapeHtml(number)} ${escapeHtml(bp.type || "breakpoint")}</span>
        <span>${enabled ? "启用" : "禁用"}</span>
      </div>
      <div class="breakpoint-meta">${escapeHtml(where)}${escapeHtml(condition)}</div>
      <div class="breakpoint-actions">
        <button class="secondary" data-bp-enable="${escapeHtml(number)}">${enabled ? "禁用" : "启用"}</button>
        <button class="secondary" data-bp-condition="${escapeHtml(number)}">条件</button>
        <button class="secondary" data-bp-delete="${escapeHtml(number)}">删除</button>
      </div>
    </div>
  `;
}

async function addBreakpoint(event) {
  event.preventDefault();
  const payload = formObject($("#breakpointForm"));
  await api("/api/breakpoints", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  showToast("断点已添加");
  await refreshBreakpoints();
}

async function handleBreakpointClick(event) {
  const deleteNumber = event.target.dataset.bpDelete;
  const enableNumber = event.target.dataset.bpEnable;
  const conditionNumber = event.target.dataset.bpCondition;
  if (deleteNumber) {
    await api(`/api/breakpoints/${encodeURIComponent(deleteNumber)}`, { method: "DELETE" });
    await refreshBreakpoints();
    return;
  }
  if (enableNumber) {
    const label = event.target.textContent.trim();
    const action = label === "启用" ? "enable" : "disable";
    await api(`/api/breakpoints/${encodeURIComponent(enableNumber)}/${action}`, {
      method: "POST",
      body: "{}",
    });
    await refreshBreakpoints();
    return;
  }
  if (conditionNumber) {
    const condition = prompt("输入新的条件，留空表示清除条件", "");
    if (condition === null) return;
    await api(`/api/breakpoints/${encodeURIComponent(conditionNumber)}/condition`, {
      method: "POST",
      body: JSON.stringify({ condition }),
    });
    await refreshBreakpoints();
  }
}

async function refreshEvents() {
  const data = await api("/api/events?limit=120");
  $("#eventOutput").textContent = data.records.map((record) => record.raw).join("\n") || "(无事件)";
}

async function refreshActiveView() {
  if (state.activeTab === "disasm") return loadDisasm();
  if (state.activeTab === "memory") return loadMemory();
  if (state.activeTab === "console") return refreshEvents();
  return loadDisasm();
}

async function refreshActiveRightView() {
  if (state.activeRightTab === "symbols") return loadSymbols();
  if (state.activeRightTab === "registers") return loadRegisters();
  if (state.activeRightTab === "stack") return loadStack();
  updatePseudoMeta();
  return undefined;
}

async function refreshAll() {
  try {
    await refreshSession();
    await Promise.allSettled([refreshBreakpoints(), refreshEvents(), refreshActiveRightView()]);
    await refreshActiveView();
  } catch (error) {
    showToast(error.message, "error");
  }
}

function renderSymbols() {
  const list = $("#symbolList");
  const summary = $("#symbolSummary");
  const query = ($("#symbolSearch").value || "").trim().toLowerCase();
  const symbols = state.symbols.filter((symbol) => {
    if (!query) return true;
    return (
      String(symbol.name || "").toLowerCase().includes(query) ||
      String(symbol.address || "").toLowerCase().includes(query) ||
      String(symbol.section || "").toLowerCase().includes(query)
    );
  });

  const suffix = state.symbolsTruncated ? "，已截断" : "";
  summary.textContent = state.symbols.length
    ? `显示 ${symbols.length} / ${state.symbols.length} 个符号${suffix}`
    : state.symbolLines.length
      ? `GDB 返回 ${state.symbolLines.length} 行，未解析到地址符号`
      : "未读取符号";

  if (!symbols.length) {
    list.innerHTML = '<div class="symbol-empty">无匹配符号</div>';
    return;
  }

  list.innerHTML = `
    <table class="symbol-table">
      <thead>
        <tr>
          <th>地址</th>
          <th>符号</th>
          <th>分组</th>
        </tr>
      </thead>
      <tbody>
        ${symbols
          .map((symbol) => {
            const address = symbol.address || "";
            const name = symbol.name || "";
            const selected = isSelectedSymbol(address, name) ? " active" : "";
            return `
              <tr class="symbol-row${selected}" data-symbol-address="${escapeHtml(address)}" data-symbol-name="${escapeHtml(name)}">
                <td class="symbol-address">${escapeHtml(address)}</td>
                <td class="symbol-name" title="${escapeHtml(name)}">${escapeHtml(name)}</td>
                <td class="symbol-section" title="${escapeHtml(symbol.section || "")}">${escapeHtml(symbol.section || "")}</td>
              </tr>
            `;
          })
          .join("")}
      </tbody>
    </table>
  `;
}

async function jumpToSymbol(address, name) {
  const target = address || name;
  if (!target) return;
  if (address !== state.selectedSymbolAddress || (name || "") !== state.selectedSymbolName) {
    $("#pseudoOutput").textContent = "";
  }
  state.selectedSymbolAddress = address;
  state.selectedSymbolName = name || "";
  updatePseudoMeta();
  $("#disasmForm").elements.address.value = target;
  activateTab("disasm", { refresh: false });
  await loadDisasm();
  paintSymbolSelection();
  showToast(`已跳转到 ${name || address}`);
}

function selectSymbol(address, name) {
  const target = address || name;
  if (!target) return;
  if (address !== state.selectedSymbolAddress || (name || "") !== state.selectedSymbolName) {
    $("#pseudoOutput").textContent = "";
  }
  state.selectedSymbolAddress = address;
  state.selectedSymbolName = name || "";
  updatePseudoMeta();
  paintSymbolSelection();
}

function updatePseudoMeta() {
  const output = $("#pseudoOutput");
  const address = state.selectedSymbolAddress;
  const name = state.selectedSymbolName;
  if (output.textContent.trim()) return;
  $("#pseudoMeta").textContent = address ? `${name || "已选择函数"} @ ${address}` : name ? `${name} @ 符号名` : "未选择函数";
}

function isSelectedSymbol(address, name) {
  if (!address && !name) return false;
  return (address || "") === state.selectedSymbolAddress && (name || "") === state.selectedSymbolName;
}

function paintSymbolSelection() {
  $$("#symbolList .symbol-row").forEach((row) => {
    row.classList.toggle("active", isSelectedSymbol(row.dataset.symbolAddress || "", row.dataset.symbolName || ""));
  });
}

function handleSymbolClick(event) {
  const row = event.target.closest(".symbol-row");
  if (!row) return;
  selectSymbol(row.dataset.symbolAddress, row.dataset.symbolName);
}

async function handleSymbolDoubleClick(event) {
  const row = event.target.closest(".symbol-row");
  if (!row) return;
  await jumpToSymbol(row.dataset.symbolAddress, row.dataset.symbolName);
}

function table(headers, rows) {
  if (!rows.length) return '<div class="breakpoint-item muted">无数据</div>';
  const renderCell = (cell) => (cell && typeof cell === "object" && "__html" in cell ? cell.__html : escapeHtml(cell));
  return `
    <table>
      <thead>
        <tr>${headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("")}</tr>
      </thead>
      <tbody>
        ${rows
          .map((row) => `<tr>${row.map((cell) => `<td>${renderCell(cell)}</td>`).join("")}</tr>`)
          .join("")}
      </tbody>
    </table>
  `;
}

function activateTab(tab, options = {}) {
  state.activeTab = tab;
  $$(".tabs button[data-tab]").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
  $$(".view").forEach((view) => view.classList.toggle("active", view.id === `view-${tab}`));
  if (options.refresh !== false) {
    refreshActiveView().catch((error) => showToast(error.message, "error"));
  }
}

function activateRightTab(tab) {
  state.activeRightTab = tab;
  $$(".right-tabs button").forEach((button) => button.classList.toggle("active", button.dataset.rightTab === tab));
  $$(".right-view").forEach((view) => view.classList.toggle("active", view.id === `right-${tab}`));
  refreshActiveRightView().catch((error) => showToast(error.message, "error"));
}

function bindEvents() {
  $("#updateCheckBtn").addEventListener("click", () => checkForUpdates().catch((error) => showToast(error.message, "error")));
  $("#connectForm").addEventListener("submit", (event) => connect(event).catch((error) => showToast(error.message, "error")));
  $("#disconnectBtn").addEventListener("click", () => disconnect().catch((error) => showToast(error.message, "error")));
  $("#breakpointForm").addEventListener("submit", (event) =>
    addBreakpoint(event).catch((error) => showToast(error.message, "error")),
  );
  $("#breakpointList").addEventListener("click", (event) =>
    handleBreakpointClick(event).catch((error) => showToast(error.message, "error")),
  );
  $$(".control-grid button[data-control]").forEach((button) => {
    button.addEventListener("click", () => runControl(button.dataset.control).catch((error) => showToast(error.message, "error")));
  });
  $$(".tabs button[data-tab]").forEach((button) => button.addEventListener("click", () => activateTab(button.dataset.tab)));
  $$(".right-tabs button").forEach((button) =>
    button.addEventListener("click", () => activateRightTab(button.dataset.rightTab)),
  );
  $("#refreshBtn").addEventListener("click", () => refreshAll());
  $("#eventRefresh").addEventListener("click", () => refreshEvents().catch((error) => showToast(error.message, "error")));
  $("#registerRefresh").addEventListener("click", () => loadRegisters().catch((error) => showToast(error.message, "error")));
  $("#stackRefresh").addEventListener("click", () => loadStack().catch((error) => showToast(error.message, "error")));
  $("#disasmForm").addEventListener("submit", (event) => loadDisasm(event).catch((error) => showToast(error.message, "error")));
  $("#disasmOutput").addEventListener("wheel", (event) =>
    handleDisasmWheel(event).catch((error) => showToast(error.message, "error")),
  );
  $("#memoryForm").addEventListener("submit", (event) => loadMemory(event).catch((error) => showToast(error.message, "error")));
  $("#symbolsForm").addEventListener("submit", (event) => loadSymbols(event).catch((error) => showToast(error.message, "error")));
  $("#symbolRefresh").addEventListener("click", () => loadSymbols().catch((error) => showToast(error.message, "error")));
  $("#symbolSearch").addEventListener("input", renderSymbols);
  $("#symbolList").addEventListener("click", handleSymbolClick);
  $("#symbolList").addEventListener("dblclick", (event) =>
    handleSymbolDoubleClick(event).catch((error) => showToast(error.message, "error")),
  );
  $("#pseudoDecompile").addEventListener("click", () => loadPseudoC().catch((error) => showToast(error.message, "error")));
  $("#pseudoClear").addEventListener("click", clearPseudoC);
  $("#decompilerForm").addEventListener("change", saveDecompilerForm);
  $("#decompilerForm").addEventListener("input", saveDecompilerForm);
  $("#commandForm").addEventListener("submit", (event) => runCommand(event).catch((error) => showToast(error.message, "error")));
  window.addEventListener("keydown", handleGlobalShortcut);
}

restoreConnectForm();
restoreDecompilerForm();
initResizableLayout();
bindEvents();
refreshSession().catch(() => {});
refreshToolingHint().catch(() => {});
setInterval(() => {
  refreshSession().catch(() => {});
  refreshEvents().catch(() => {});
}, 3000);
