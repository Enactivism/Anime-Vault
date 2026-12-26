const searchInput = document.getElementById("searchInput");
const posterGrid = document.getElementById("posterGrid");
const visibleCount = document.getElementById("visibleCount");
const emptyState = document.getElementById("emptyState");

const backupServerUrl = document.getElementById("backupServerUrl");
const backupServerToken = document.getElementById("backupServerToken");
const backupMessage = document.querySelector("[data-backup-message]");
const backupStateNodes = document.querySelectorAll("[data-backup-state]");
const backupTest = document.querySelector("[data-backup-test]");
const backupUpload = document.querySelector("[data-backup-upload]");
const backupRefresh = document.querySelector("[data-backup-refresh]");
const catalogExport = document.querySelector("[data-catalog-export]");
const catalogImport = document.querySelector("[data-catalog-import]");
const catalogFile = document.querySelector("[data-catalog-file]");
const catalogMessage = document.querySelector("[data-catalog-message]");
const RELOAD_DELAY_MS = 1500;

/* 备份逻辑放在 backup-client.js。正常情况下 index.html 已经用 defer 先加载它；
 * 这里再兜底一次，避免页面 HTML 是旧版本（没有 script 标签）时整个面板失去响应。 */
const loadBackupClient = () =>
  window.AnimeVaultBackup
    ? Promise.resolve(window.AnimeVaultBackup)
    : new Promise((resolve) => {
        const script = document.createElement("script");
        script.src = "/static/backup-client.js";
        script.addEventListener("load", () => resolve(window.AnimeVaultBackup || null), { once: true });
        script.addEventListener("error", () => resolve(null), { once: true });
        document.head.appendChild(script);
      });

if (catalogExport || backupServerUrl) {
  void loadBackupClient().then((backupApi) => {
    if (!backupApi) {
      setBackupMessageForMissingClient();
      return;
    }
    if (catalogExport && catalogImport && catalogFile && catalogMessage) {
      setUpCatalogFiles(backupApi);
    }
    if (backupServerUrl instanceof HTMLInputElement && backupServerToken instanceof HTMLInputElement) {
      setUpBackupPanel(backupApi);
    }
  });
}

const setBackupMessageForMissingClient = () => {
  for (const message of [backupMessage, catalogMessage]) {
    if (message) {
      message.hidden = false;
      message.textContent = "备份脚本加载失败，请刷新页面重试。";
      message.dataset.state = "error";
    }
  }
  setTransferBusy(true);
};

function setTransferBusy(busy) {
  for (const button of [catalogExport, catalogImport, backupTest, backupUpload, backupRefresh]) {
    if (button) button.disabled = busy;
  }
}

function setUpCatalogFiles(backupApi) {
  let hideTimer;
  const showMessage = (text, state) => {
    window.clearTimeout(hideTimer);
    catalogMessage.textContent = text;
    catalogMessage.dataset.state = state;
    catalogMessage.hidden = false;
  };

  catalogExport.addEventListener("click", async () => {
    setTransferBusy(true);
    showMessage("正在打包番剧资料与图片…", "pending");
    try {
      const { blob, filename, animeCount, imageCount } = await backupApi.exportCatalogArchive();
      const link = document.createElement("a");
      const date = backupApi.formatExportedAt(Date.now() / 1000).slice(0, 10);
      link.download = filename || `anime-vault-${date}.zip`;
      link.href = URL.createObjectURL(blob);
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      const summary =
        animeCount !== null
          ? `已导出 ${animeCount} 部番剧的资料${imageCount ? `（含 ${imageCount} 张图片）` : ""}。`
          : "已导出番剧资料压缩包。";
      showMessage(summary, "success");
      hideTimer = window.setTimeout(() => { catalogMessage.hidden = true; }, 4000);
    } catch (error) {
      showMessage(error.message || "导出失败，请重试。", "error");
    } finally {
      setTransferBusy(false);
    }
  });

  catalogImport.addEventListener("click", () => catalogFile.click());
  catalogFile.addEventListener("change", async () => {
    const file = catalogFile.files[0];
    if (!file) return;
    catalogFile.value = "";
    setTransferBusy(true);
    showMessage("正在导入番剧资料与图片…", "pending");
    try {
      const { animeCount, imageCount } = await backupApi.importCatalogFile(file);
      const summary = `已导入 ${animeCount} 部番剧的资料${imageCount ? `（含 ${imageCount} 张图片）` : ""}，正在刷新馆藏…`;
      showMessage(summary, "success");
      window.setTimeout(() => window.location.reload(), RELOAD_DELAY_MS);
    } catch (error) {
      showMessage(error.message || "导入失败，请检查压缩包后重试。", "error");
      setTransferBusy(false);
    }
  });
}

function setUpBackupPanel(backupApi) {
  const BACKUP_URL_KEY = "anime-vault-backup-url";
  const BACKUP_TOKEN_KEY = "anime-vault-backup-token";
  const SAVE_DEBOUNCE_MS = 400;

  const backupButtons = [backupTest, backupUpload, backupRefresh].filter(
    (button) => button instanceof HTMLButtonElement
  );
  backupButtons.forEach((button) => {
    button.dataset.label = button.textContent;
  });

  let saveTimer = null;
  let checkSequence = 0;

  backupServerUrl.value = localStorage.getItem(BACKUP_URL_KEY) || "";
  backupServerToken.value = localStorage.getItem(BACKUP_TOKEN_KEY) || "";

  const readBackupConfig = () => ({
    url: backupServerUrl.value.trim(),
    token: backupServerToken.value.trim(),
    pageProtocol: window.location.protocol,
  });

  const saveBackupConfig = () => {
    localStorage.setItem(BACKUP_URL_KEY, backupServerUrl.value.trim());
    localStorage.setItem(BACKUP_TOKEN_KEY, backupServerToken.value.trim());
  };

  const scheduleBackupSave = () => {
    if (saveTimer !== null) {
      window.clearTimeout(saveTimer);
    }
    saveTimer = window.setTimeout(() => {
      saveTimer = null;
      saveBackupConfig();
    }, SAVE_DEBOUNCE_MS);
  };

  /* 徽标同时出现在面板标题和面板内部，收起时也能看到连接状态。 */
  const setBackupState = (status) => {
    const text = backupApi.badgeText(status);
    const level = backupApi.badgeLevel(status);
    backupStateNodes.forEach((node) => {
      if (node instanceof HTMLElement) {
        node.textContent = text;
        node.dataset.state = level;
      }
    });
  };

  const setBackupMessage = (message, state = "info") => {
    if (backupMessage instanceof HTMLElement) {
      backupMessage.textContent = message;
      backupMessage.dataset.state = state;
    }
  };

  const setBackupBusy = (activeButton, busyLabel) => {
    setTransferBusy(Boolean(activeButton));
    backupButtons.forEach((button) => {
      button.textContent = button === activeButton ? busyLabel : button.dataset.label;
    });
  };

  /* 把操作失败的 reason 映射成徽标状态和提示语气。 */
  const describeBackupFailure = (error) => {
    const reason = error && error.reason;
    if (reason === "empty-url") return { status: "idle", state: "warning", hint: false };
    if (reason === "invalid-url" || reason === "invalidUrl") return { status: "invalidUrl", state: "warning", hint: false };
    if (reason === "config") return { status: "noToken", state: "warning", hint: false };
    if (reason === "blocked") return { status: "blocked", state: "error", hint: false };
    if (reason === "timeout") return { status: "timeout", state: "error", hint: true };
    if (reason === "network") return { status: "unreachable", state: "error", hint: true };
    if (reason === "empty") return { status: "empty", state: "warning", hint: false };
    if (reason === "local") return { status: null, state: "error", hint: false };
    if (reason === "remote") {
      const unauthorized = error.status === 401 || error.status === 403;
      return { status: unauthorized ? "unauthorized" : "serverError", state: "error", hint: !unauthorized };
    }
    return { status: "failed", state: "error", hint: true };
  };

  const reportBackupFailure = (error) => {
    const outcome = describeBackupFailure(error);
    const message = error && error.message ? error.message : "操作失败，请重试。";
    if (outcome.status) {
      setBackupState(outcome.status);
    }
    setBackupMessage(outcome.hint ? `${message} 也可以点击“测试连接”查看详细原因。` : message, outcome.state);
  };

  /* 检查连接：以带令牌访问 /api/backup 的真实结果为准。 */
  const runBackupCheck = async () => {
    const config = readBackupConfig();
    if (!config.url || !config.token) {
      setBackupState("idle");
      setBackupMessage("请先填写备份服务器地址和访问令牌，然后点击“测试连接”。", "warning");
      return null;
    }
    const sequence = ++checkSequence;
    setBackupState("checking");
    setBackupMessage("正在检查与备份服务器的连接…", "pending");
    const result = await backupApi.checkConnection(config);
    if (sequence !== checkSequence) {
      return null; /* 已经有更新的检查在进行，丢弃过期结果 */
    }
    setBackupState(result.status);
    const detail = result.detail && result.detail !== result.message ? `（${result.detail}）` : "";
    const state = result.ok ? "success" : result.level === "error" ? "error" : "warning";
    setBackupMessage(`${result.message}${detail}`, state);
    return result;
  };

  backupServerUrl.addEventListener("input", scheduleBackupSave);
  backupServerToken.addEventListener("input", scheduleBackupSave);
  backupServerUrl.addEventListener("change", () => {
    saveBackupConfig();
    void runBackupCheck();
  });
  backupServerToken.addEventListener("change", () => {
    saveBackupConfig();
    void runBackupCheck();
  });

  backupTest?.addEventListener("click", async () => {
    saveBackupConfig();
    setBackupBusy(backupTest, "检测中…");
    try {
      await runBackupCheck();
    } catch (error) {
      setBackupState("failed");
      setBackupMessage(error && error.message ? `检测失败：${error.message}` : "检测失败，请重试。", "error");
    } finally {
      setBackupBusy(null);
    }
  });

  backupUpload?.addEventListener("click", async () => {
    saveBackupConfig();
    setBackupBusy(backupUpload, "上传中…");
    setBackupState("checking");
    setBackupMessage("正在将番剧资料上传到备份服务器…", "pending");
    try {
      const result = await backupApi.uploadBackup(readBackupConfig());
      setBackupState("ok");
      setBackupMessage(result.message, "success");
    } catch (error) {
      reportBackupFailure(error);
    } finally {
      setBackupBusy(null);
    }
  });

  backupRefresh?.addEventListener("click", async () => {
    saveBackupConfig();
    setBackupBusy(backupRefresh, "刷新中…");
    setBackupState("checking");
    setBackupMessage("正在从备份服务器下载并导入数据…", "pending");
    let reloading = false;
    try {
      const result = await backupApi.refreshFromBackup(readBackupConfig());
      setBackupState("ok");
      setBackupMessage(`${result.message} 页面即将重新加载…`, "success");
      reloading = true;
      window.setTimeout(() => window.location.reload(), RELOAD_DELAY_MS);
    } catch (error) {
      reportBackupFailure(error);
    } finally {
      if (!reloading) {
        setBackupBusy(null);
      }
    }
  });

  /* 打开首页时自动检查一次，让连接状态无需手动操作即可见。 */
  if (backupServerUrl.value.trim() && backupServerToken.value.trim()) {
    void runBackupCheck();
  } else {
    setBackupState("idle");
  }
}

document.querySelectorAll("[data-copy-subscription]").forEach((button) => {
  if (!(button instanceof HTMLButtonElement)) {
    return;
  }

  const labelNode = button.querySelector("[data-copy-label]");
  const getLabel = () => (labelNode ? labelNode.textContent : button.textContent);
  const setLabel = (text) => {
    if (labelNode) {
      labelNode.textContent = text;
    } else {
      button.textContent = text;
    }
  };
  const originalLabel = getLabel();
  let resetTimer;

  const copyText = async (value) => {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
      return;
    }

    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const copied = document.execCommand("copy");
    textarea.remove();
    if (!copied) {
      throw new Error("Clipboard copy failed");
    }
  };

  button.addEventListener("click", async () => {
    const value = button.dataset.copyValue || "";
    if (!value) {
      return;
    }

    window.clearTimeout(resetTimer);
    try {
      await copyText(value);
      button.classList.add("is-copied");
      setLabel("已复制 Animeko 订阅");
      resetTimer = window.setTimeout(() => {
        button.classList.remove("is-copied");
        setLabel(originalLabel);
      }, 1800);
    } catch {
      button.classList.remove("is-copied");
      setLabel("复制失败，请手动复制");
      resetTimer = window.setTimeout(() => {
        setLabel(originalLabel);
      }, 2400);
    }
  });
});

const backupPanels = Array.from(document.querySelectorAll(".backup-panel")).filter(
  (panel) => panel instanceof HTMLDetailsElement,
);
if (backupPanels.length) {
  document.addEventListener("click", (event) => {
    backupPanels.forEach((panel) => {
      if (!panel.open) {
        return;
      }
      if (event.target instanceof Node && !panel.contains(event.target)) {
        panel.open = false;
      }
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") {
      return;
    }
    backupPanels.forEach((panel) => {
      if (panel.open) {
        panel.open = false;
      }
    });
  });
}

const devicePanel = document.querySelector("[data-device-panel]");
if (devicePanel instanceof HTMLDetailsElement) {
  const selectNode = devicePanel.querySelector("[data-device-select]");
  const stateBadge = devicePanel.querySelector("[data-device-global-state]");
  const messageNode = devicePanel.querySelector("[data-device-message]");
  const nameInput = document.getElementById("deviceName");
  const saveBtn = devicePanel.querySelector("[data-device-save]");
  const syncBtn = devicePanel.querySelector("[data-device-sync]");

  const setDeviceMsg = (text, state = "info") => {
    if (messageNode instanceof HTMLElement) {
      messageNode.textContent = text;
      messageNode.dataset.state = state;
    }
  };
  const setDeviceBusy = (busy) => {
    devicePanel.querySelectorAll("button, select").forEach((el) => {
      if (el instanceof HTMLButtonElement || el instanceof HTMLSelectElement) {
        el.disabled = busy;
      }
    });
    if (!busy && syncBtn instanceof HTMLButtonElement && selectNode instanceof HTMLSelectElement) {
      syncBtn.disabled = (Number.parseInt(selectNode.value, 10) || 0) === 0;
    }
  };

  selectNode?.addEventListener("change", async () => {
    if (!(selectNode instanceof HTMLSelectElement)) return;
    const deviceId = Number.parseInt(selectNode.value, 10) || 0;
    setDeviceBusy(true);
    setDeviceMsg("正在切换当前设备…", "pending");
    try {
      const resp = await fetch("/api/devices/select", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: deviceId }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || `切换失败（HTTP ${resp.status}）`);
      }
      if (stateBadge instanceof HTMLElement) {
        stateBadge.textContent = data.active_device_name || "默认";
        stateBadge.dataset.state = data.active_device_id > 0 ? "ok" : "idle";
      }
      setDeviceMsg(`已切换到：${data.active_device_name || "默认（主配置）"}，正在刷新页面…`, "success");
      window.setTimeout(() => window.location.reload(), 400);
    } catch (error) {
      setDeviceMsg(error.message || "切换失败，请重试。", "error");
      setDeviceBusy(false);
    }
  });

  syncBtn?.addEventListener("click", async () => {
    const deviceId = selectNode instanceof HTMLSelectElement
      ? (Number.parseInt(selectNode.value, 10) || 0)
      : 0;
    if (!deviceId) {
      setDeviceMsg("请先选择一个设备，再点击同步。", "warning");
      return;
    }
    setDeviceBusy(true);
    setDeviceMsg("正在同步当前设备的剧集链接与 M3U8 备份…", "pending");
    try {
      const resp = await fetch("/api/devices/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: deviceId }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || `同步失败（HTTP ${resp.status}）`);
      }
      setDeviceMsg(`同步完成：已保存 ${data.synced_count} 部番剧的链接与 M3U8 备份。`, "success");
      window.setTimeout(() => window.location.reload(), 600);
    } catch (error) {
      setDeviceMsg(error.message || "同步失败，请重试。", "error");
      setDeviceBusy(false);
    }
  });

  saveBtn?.addEventListener("click", async () => {
    const name = nameInput instanceof HTMLInputElement ? nameInput.value.trim() : "";
    if (!name) {
      setDeviceMsg("请输入设备名称。", "warning");
      return;
    }
    setDeviceBusy(true);
    setDeviceMsg("正在添加设备并备份当前链接与 M3U8…", "pending");
    try {
      const resp = await fetch("/api/devices", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || `添加失败（HTTP ${resp.status}）`);
      }
      setDeviceMsg(`已添加并切换到“${data.device.name}”，正在刷新页面…`, "success");
      window.setTimeout(() => window.location.reload(), 450);
    } catch (error) {
      setDeviceMsg(error.message || "添加失败，请重试。", "error");
      setDeviceBusy(false);
    }
  });

  devicePanel.querySelectorAll("[data-device-delete]").forEach((btn) => {
    if (!(btn instanceof HTMLButtonElement)) return;
    btn.addEventListener("click", async () => {
      const deviceId = Number.parseInt(btn.dataset.deviceDelete || "0", 10);
      if (!deviceId || !window.confirm("确定删除这个设备及其保存的链接备份吗？")) {
        return;
      }
      setDeviceBusy(true);
      try {
        const resp = await fetch("/api/devices/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: deviceId }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data.error || `删除失败（HTTP ${resp.status}）`);
        }
        setDeviceMsg("已删除设备配置，正在刷新页面…", "success");
        window.setTimeout(() => window.location.reload(), 350);
      } catch (error) {
        setDeviceMsg(error.message || "删除失败，请重试。", "error");
        setDeviceBusy(false);
      }
    });
  });
}

const bangumiSettingsPanel = document.querySelector("[data-bangumi-settings-panel]");
if (bangumiSettingsPanel instanceof HTMLDetailsElement) {
  const tokenInput = document.getElementById("bangumiToken");
  const uaInput = document.getElementById("bangumiUserAgent");
  const autoSyncInput = document.getElementById("bangumiAutoSync");
  const stateBadge = bangumiSettingsPanel.querySelector("[data-bangumi-global-state]");
  const messageNode = bangumiSettingsPanel.querySelector("[data-bangumi-global-message]");
  const saveButton = bangumiSettingsPanel.querySelector("[data-bangumi-save]");
  const syncAllButton = bangumiSettingsPanel.querySelector("[data-bangumi-sync-all]");
  const clearButton = bangumiSettingsPanel.querySelector("[data-bangumi-clear]");
  const actionButtons = [saveButton, syncAllButton, clearButton].filter(
    (btn) => btn instanceof HTMLButtonElement,
  );

  const setGlobalState = (text, level) => {
    if (stateBadge instanceof HTMLElement) {
      stateBadge.textContent = text;
      stateBadge.dataset.state = level;
    }
  };
  const setGlobalMessage = (text, state = "info") => {
    if (messageNode instanceof HTMLElement) {
      messageNode.textContent = text;
      messageNode.dataset.state = state;
    }
  };
  const setGlobalBusy = (busy) => {
    actionButtons.forEach((btn) => {
      btn.disabled = busy;
    });
  };

  saveButton?.addEventListener("click", async () => {
    setGlobalBusy(true);
    setGlobalState("验证中", "checking");
    setGlobalMessage("正在验证 Bangumi Personal Access Token…", "pending");
    try {
      const response = await fetch("/api/bangumi/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          access_token: tokenInput instanceof HTMLInputElement ? tokenInput.value.trim() : "",
          user_agent: uaInput instanceof HTMLInputElement ? uaInput.value.trim() : "",
          auto_sync: autoSyncInput instanceof HTMLInputElement ? autoSyncInput.checked : true,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.error || `保存失败（HTTP ${response.status}）`);
      }
      if (tokenInput instanceof HTMLInputElement) {
        tokenInput.value = "";
        tokenInput.placeholder = `已保存（${data.token_hint || "••••"}），留空保持不变`;
      }
      setGlobalState(data.username ? `已连接 @${data.username}` : "已连接", "ok");
      setGlobalMessage(`验证成功：${data.nickname || data.username || "Bangumi 用户"}。进入番剧详情页即可绑定条目并同步进度。`, "success");
    } catch (error) {
      setGlobalState("验证失败", "error");
      setGlobalMessage(error.message || "保存失败，请重试。", "error");
    } finally {
      setGlobalBusy(false);
    }
  });

  syncAllButton?.addEventListener("click", async () => {
    setGlobalBusy(true);
    setGlobalState("同步中", "checking");
    setGlobalMessage("正在从 Bangumi 同步全部已绑定番剧的进度…", "pending");
    try {
      const response = await fetch("/api/bangumi/sync-all", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.error || `同步失败（HTTP ${response.status}）`);
      }
      if (data.total === 0) {
        setGlobalState("已连接", "ok");
        setGlobalMessage("目前还没有绑定任何 Bangumi 条目，请先在番剧详情页绑定。", "info");
        return;
      }
      if (data.failed > 0) {
        setGlobalState("部分失败", "warn");
        setGlobalMessage(`已同步 ${data.synced}/${data.total} 部，${data.failed} 部失败：${(data.errors || [])[0] || ""}`, "warning");
      } else {
        setGlobalState("已同步", "ok");
        setGlobalMessage(`已同步 ${data.synced} 部番剧的 Bangumi 进度，页面即将刷新…`, "success");
        window.setTimeout(() => window.location.reload(), RELOAD_DELAY_MS);
      }
    } catch (error) {
      setGlobalState("同步失败", "error");
      setGlobalMessage(error.message || "同步失败，请重试。", "error");
    } finally {
      setGlobalBusy(false);
    }
  });

  clearButton?.addEventListener("click", async () => {
    if (!window.confirm("确定清除已保存的 Bangumi Access Token 吗？已绑定的条目 ID 会保留。")) {
      return;
    }
    setGlobalBusy(true);
    try {
      const response = await fetch("/api/bangumi/settings/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      if (!response.ok) {
        throw new Error(`清除失败（HTTP ${response.status}）`);
      }
      if (tokenInput instanceof HTMLInputElement) {
        tokenInput.value = "";
        tokenInput.placeholder = "粘贴 Personal Access Token";
      }
      setGlobalState("未配置", "idle");
      setGlobalMessage("已清除 Bangumi 访问令牌。", "info");
    } catch (error) {
      setGlobalMessage(error.message || "清除失败，请重试。", "error");
    } finally {
      setGlobalBusy(false);
    }
  });
}

const bangumiDetailPanel = document.querySelector("[data-bangumi-panel]");
if (bangumiDetailPanel instanceof HTMLElement) {
  const messageNode = bangumiDetailPanel.querySelector("[data-bangumi-message]");
  const stateBadge = bangumiDetailPanel.querySelector("[data-bangumi-state]");
  const progressFill = bangumiDetailPanel.querySelector("[data-bangumi-progress-fill]");
  const progressText = bangumiDetailPanel.querySelector("[data-bangumi-progress-text]");
  const statusSelect = bangumiDetailPanel.querySelector("[data-bangumi-status-select]");
  const epInput = bangumiDetailPanel.querySelector("[data-bangumi-ep-input]");
  const lastPlayedValue = document.querySelector("[data-last-played-value]");
  const bindUrl = bangumiDetailPanel.dataset.bindUrl || "";
  const searchUrl = bangumiDetailPanel.dataset.searchUrl || "";
  const syncUrl = bangumiDetailPanel.dataset.syncUrl || "";
  const statusUrl = bangumiDetailPanel.dataset.statusUrl || "";
  const episodeUrl = bangumiDetailPanel.dataset.episodeUrl || "";

  const setMessage = (text, state = "info") => {
    if (messageNode instanceof HTMLElement) {
      messageNode.textContent = text;
      messageNode.dataset.state = state;
    }
  };
  const setStateBadge = (text, level) => {
    if (stateBadge instanceof HTMLElement) {
      stateBadge.textContent = text;
      stateBadge.dataset.state = level;
    }
  };
  const setPanelBusy = (busy) => {
    bangumiDetailPanel.querySelectorAll("button, select").forEach((el) => {
      if (el instanceof HTMLButtonElement || el instanceof HTMLSelectElement) {
        el.disabled = busy;
      }
    });
  };
  const requestJson = async (url, payload) => {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || `操作失败（HTTP ${response.status}）`);
    }
    return data;
  };

  const applyCardProgressState = (card, pct) => {
    const safePct = Math.max(0, Math.min(100, Math.round(pct)));
    card.style.setProperty("--ep-progress", `${safePct}%`);
    card.classList.toggle("episode-card--watched", safePct >= 100);
    card.classList.toggle("episode-card--in-progress", safePct > 0 && safePct < 100);
    card.classList.toggle("episode-card--unwatched", safePct <= 0);
  };

  const applyEpisodeBadges = (watchedList) => {
    const watchedSet = new Set((watchedList || []).map((n) => Number(n)));
    document.querySelectorAll(".episode-card").forEach((card) => {
      const epAttr = Number(card.getAttribute("data-bgm-episode") || card.getAttribute("data-episode-number") || 0);
      if (!epAttr) return;
      const existing = card.querySelector("[data-bgm-watched-badge]");
      if (watchedSet.has(epAttr)) {
        if (!existing) {
          const badge = document.createElement("span");
          badge.className = "episode-card__bgm-badge";
          badge.dataset.bgmWatchedBadge = "";
          badge.textContent = "BGM 已看";
          card.appendChild(badge);
        }
        applyCardProgressState(card, 100);
      } else {
        if (existing) {
          existing.remove();
        }
        const localCompleted = card.getAttribute("data-progress-completed") === "1";
        const pos = Number(card.getAttribute("data-progress-position") || 0);
        const dur = Number(card.getAttribute("data-progress-duration") || 0);
        if (localCompleted) {
          applyCardProgressState(card, 100);
        } else if (dur > 0 && pos > 0) {
          applyCardProgressState(card, Math.max(1, Math.min(99, (pos / dur) * 100)));
        } else {
          applyCardProgressState(card, 0);
        }
      }
    });
  };

  const applyState = (state) => {
    if (!state) return;
    const epStatus = Number(state.ep_status || 0);
    const total = Number(state.total_episodes || 0);
    const pct = total > 0 ? Math.min(100, Math.round((epStatus / total) * 100)) : 0;
    if (progressFill instanceof HTMLElement) {
      progressFill.style.width = `${pct}%`;
    }
    if (progressText instanceof HTMLElement) {
      progressText.textContent = total > 0 ? `${epStatus} / ${total} 集` : `已看 ${epStatus} 集`;
    }
    if (statusSelect instanceof HTMLSelectElement && state.collection_type > 0) {
      statusSelect.value = String(state.collection_type);
    }
    applyEpisodeBadges(state.watched_episodes || []);
    setStateBadge("已同步", "ok");
  };

  const bindSubject = async (subjectId) => {
    setPanelBusy(true);
    setMessage("正在绑定 Bangumi 条目并拉取进度…", "pending");
    try {
      const data = await requestJson(bindUrl, { subject_id: subjectId });
      if (data.warning) {
        setMessage(`${data.warning} 页面即将刷新…`, "warning");
      } else {
        setMessage("绑定成功，正在刷新页面…", "success");
      }
      window.setTimeout(() => window.location.reload(), 600);
    } catch (error) {
      setMessage(error.message || "绑定失败，请重试。", "error");
      setPanelBusy(false);
    }
  };

  const searchInput = bangumiDetailPanel.querySelector("[data-bangumi-search-input]");
  const searchBtn = bangumiDetailPanel.querySelector("[data-bangumi-search-button]");
  const directBindBtn = bangumiDetailPanel.querySelector("[data-bangumi-direct-bind]");
  const resultsNode = bangumiDetailPanel.querySelector("[data-bangumi-results]");

  const runSearch = async () => {
    if (!(searchInput instanceof HTMLInputElement) || !(resultsNode instanceof HTMLElement)) return;
    const keyword = searchInput.value.trim();
    if (!keyword) {
      setMessage("请输入要搜索的番剧名称或 Bangumi 条目链接。", "warning");
      return;
    }
    if (/bgm\.tv\/subject\/\d+|bangumi\.tv\/subject\/\d+|chii\.in\/subject\/\d+|^\d+$/i.test(keyword)) {
      await bindSubject(keyword);
      return;
    }
    setPanelBusy(true);
    setMessage("正在搜索 Bangumi 动画条目…", "pending");
    resultsNode.hidden = true;
    resultsNode.innerHTML = "";
    try {
      const response = await fetch(`${searchUrl}?q=${encodeURIComponent(keyword)}`);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.error || `搜索失败（HTTP ${response.status}）`);
      }
      const results = Array.isArray(data.results) ? data.results : [];
      if (!results.length) {
        setMessage("未找到匹配的 Bangumi 动画条目，可以换个关键词或直接输入条目 ID。", "warning");
        return;
      }
      results.forEach((item) => {
        const row = document.createElement("div");
        row.className = "bangumi-result-item";
        const info = document.createElement("div");
        info.className = "bangumi-result-info";
        const title = document.createElement("strong");
        title.textContent = item.name_cn || item.name || `#${item.id}`;
        const meta = document.createElement("small");
        const parts = [`ID ${item.id}`];
        if (item.date) parts.push(item.date);
        if (item.eps > 0) parts.push(`${item.eps} 集`);
        if (item.name && item.name_cn && item.name !== item.name_cn) parts.push(item.name);
        meta.textContent = parts.join(" · ");
        info.append(title, meta);

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "backup-button";
        btn.textContent = "绑定";
        btn.addEventListener("click", () => {
          void bindSubject(String(item.id));
        });
        row.append(info, btn);
        resultsNode.appendChild(row);
      });
      resultsNode.hidden = false;
      setMessage(`找到 ${results.length} 个候选条目，请选择对应番剧点击“绑定”。`, "success");
    } catch (error) {
      setMessage(error.message || "搜索失败，请重试。", "error");
    } finally {
      setPanelBusy(false);
    }
  };

  searchBtn?.addEventListener("click", () => void runSearch());
  searchInput?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      void runSearch();
    }
  });
  directBindBtn?.addEventListener("click", () => {
    if (searchInput instanceof HTMLInputElement) {
      void bindSubject(searchInput.value.trim());
    }
  });

  bangumiDetailPanel.querySelector("[data-bangumi-sync]")?.addEventListener("click", async () => {
    setPanelBusy(true);
    setStateBadge("同步中", "checking");
    setMessage("正在拉取 Bangumi 最新追番进度…", "pending");
    try {
      const data = await requestJson(syncUrl, {});
      applyState(data.state);
      setMessage(`同步完成：${data.state.collection_label} · ${data.state.ep_status}${data.state.total_episodes ? ` / ${data.state.total_episodes}` : ""} 集。`, "success");
    } catch (error) {
      setStateBadge("同步失败", "error");
      setMessage(error.message || "同步失败，请重试。", "error");
    } finally {
      setPanelBusy(false);
    }
  });

  bangumiDetailPanel.querySelector("[data-bangumi-unbind]")?.addEventListener("click", async () => {
    if (!window.confirm("确定解绑当前 Bangumi 条目吗？（不会删除 Bangumi 账号上的记录）")) {
      return;
    }
    await bindSubject(0);
  });

  statusSelect?.addEventListener("change", async () => {
    if (!(statusSelect instanceof HTMLSelectElement)) return;
    const type = Number(statusSelect.value);
    if (!type) return;
    setPanelBusy(true);
    setStateBadge("更新中", "checking");
    setMessage("正在更新 Bangumi 收藏状态…", "pending");
    try {
      const data = await requestJson(statusUrl, { type });
      applyState(data.state);
      setMessage(`已将 Bangumi 收藏状态更新为“${data.state.collection_label}”。`, "success");
    } catch (error) {
      setStateBadge("失败", "error");
      setMessage(error.message || "更新状态失败，请重试。", "error");
    } finally {
      setPanelBusy(false);
    }
  });

  const markEpisode = async (mode) => {
    if (!(epInput instanceof HTMLInputElement)) return;
    const episodeNumber = Number.parseInt(epInput.value, 10);
    if (!Number.isFinite(episodeNumber) || episodeNumber <= 0) {
      setMessage("请输入大于 0 的集数。", "warning");
      return;
    }
    setPanelBusy(true);
    setStateBadge("上报中", "checking");
    setMessage(
      mode === "upto"
        ? `正在将第 1~${episodeNumber} 集同步为“看过”…`
        : `正在将第 ${episodeNumber} 集同步为“看过”…`,
      "pending",
    );
    try {
      const data = await requestJson(episodeUrl, {
        episode_number: episodeNumber,
        status: 2,
        mode,
      });
      applyState(data.state);
      if (lastPlayedValue instanceof HTMLElement) {
        lastPlayedValue.textContent = String(episodeNumber);
      }
      if (data.state.total_episodes <= 0 || episodeNumber < data.state.total_episodes) {
        epInput.value = String(episodeNumber + 1);
      }
      setMessage(
        mode === "upto"
          ? `已同步：第 1~${episodeNumber} 集标记为已看。`
          : `已同步：第 ${episodeNumber} 集标记为已看。`,
        "success",
      );
    } catch (error) {
      setStateBadge("失败", "error");
      setMessage(error.message || "更新剧集进度失败，请重试。", "error");
    } finally {
      setPanelBusy(false);
    }
  };

  bangumiDetailPanel.querySelector("[data-bangumi-mark-one]")?.addEventListener("click", () => {
    void markEpisode("single");
  });
  bangumiDetailPanel.querySelector("[data-bangumi-mark-upto]")?.addEventListener("click", () => {
    void markEpisode("upto");
  });

  const runBatchAction = async (payload, pendingText, successText) => {
    setPanelBusy(true);
    setStateBadge("批量同步中", "checking");
    setMessage(pendingText, "pending");
    try {
      const data = await requestJson(episodeUrl, payload);
      applyState(data.state);
      if (data.state.collection_type === 2 && statusSelect instanceof HTMLSelectElement) {
        statusSelect.value = "2";
      }
      setMessage(
        `${successText}（共 ${data.updated_count ?? data.state.ep_status} 集）`,
        "success",
      );
      return data;
    } catch (error) {
      setStateBadge("失败", "error");
      setMessage(error.message || "批量更新失败，请重试。", "error");
      return null;
    } finally {
      setPanelBusy(false);
    }
  };

  bangumiDetailPanel.querySelector("[data-bangumi-mark-all]")?.addEventListener("click", () => {
    if (!window.confirm("确定将该番剧在 Bangumi 上的全部正篇剧集标记为“已看”吗？")) {
      return;
    }
    void runBatchAction(
      { mode: "all", status: 2 },
      "正在将全部正篇剧集标记为“已看”…",
      "已将全集同步为已看",
    );
  });

  const rangeStartInput = bangumiDetailPanel.querySelector("[data-bangumi-range-start]");
  const rangeEndInput = bangumiDetailPanel.querySelector("[data-bangumi-range-end]");
  const submitRange = (statusCode) => {
    if (!(rangeStartInput instanceof HTMLInputElement) || !(rangeEndInput instanceof HTMLInputElement)) {
      return;
    }
    const startEp = Number.parseInt(rangeStartInput.value, 10);
    const endEp = Number.parseInt(rangeEndInput.value, 10);
    if (!Number.isFinite(startEp) || !Number.isFinite(endEp) || startEp <= 0 || endEp <= 0) {
      setMessage("请输入大于 0 的起始和结束集数。", "warning");
      return;
    }
    const lo = Math.min(startEp, endEp);
    const hi = Math.max(startEp, endEp);
    void runBatchAction(
      { mode: "range", start_episode: lo, end_episode: hi, status: statusCode },
      statusCode === 2
        ? `正在将第 ${lo}~${hi} 集标记为“已看”…`
        : `正在取消第 ${lo}~${hi} 集的已看状态…`,
      statusCode === 2
        ? `已将第 ${lo}~${hi} 集同步为已看`
        : `已取消第 ${lo}~${hi} 集的已看状态`,
    );
  };

  bangumiDetailPanel.querySelector("[data-bangumi-mark-range]")?.addEventListener("click", () => {
    submitRange(2);
  });
  bangumiDetailPanel.querySelector("[data-bangumi-unmark-range]")?.addEventListener("click", () => {
    submitRange(0);
  });

  window.__animeVaultBangumiApplyState = applyState;
}

document.querySelectorAll("[data-delete-form]").forEach((form) => {
  if (!(form instanceof HTMLFormElement)) {
    return;
  }
  form.addEventListener("submit", (event) => {
    const title = form.dataset.animeTitle || "这部番剧";
    if (!window.confirm(`确定删除“${title}”吗？删除后不可恢复。`)) {
      event.preventDefault();
    }
  });
});

if (searchInput && posterGrid && visibleCount && emptyState) {
  const cards = Array.from(posterGrid.querySelectorAll(".poster-card"));
  const filterPills = Array.from(document.querySelectorAll("[data-mode-filter]"));
  const clearSearchBtn = document.querySelector("[data-search-clear]");
  let activeMode = "all";

  const updateFilter = () => {
    const keyword = searchInput.value.trim().toLowerCase();
    let visible = 0;

    cards.forEach((card) => {
      const matchesKeyword = card.dataset.search?.includes(keyword) ?? false;
      const cardMode = card.dataset.mode || "online";
      const matchesMode = activeMode === "all" || cardMode === activeMode;
      const matched = matchesKeyword && matchesMode;
      card.hidden = !matched;
      if (matched) {
        visible += 1;
      }
    });

    visibleCount.textContent = String(visible);
    emptyState.hidden = visible !== 0;
    if (clearSearchBtn instanceof HTMLButtonElement) {
      clearSearchBtn.hidden = keyword.length === 0;
    }
  };

  filterPills.forEach((pill) => {
    if (!(pill instanceof HTMLButtonElement)) {
      return;
    }
    pill.addEventListener("click", () => {
      activeMode = pill.dataset.modeFilter || "all";
      filterPills.forEach((btn) => {
        btn.classList.toggle("is-active", btn === pill);
      });
      updateFilter();
    });
  });

  if (clearSearchBtn instanceof HTMLButtonElement) {
    clearSearchBtn.addEventListener("click", () => {
      searchInput.value = "";
      updateFilter();
      searchInput.focus();
    });
  }

  document.addEventListener("keydown", (event) => {
    const target = event.target;
    const isTyping =
      target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement ||
      target instanceof HTMLSelectElement;
    if (event.key === "/" && !isTyping) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    } else if (event.key === "Escape" && target === searchInput && searchInput.value) {
      searchInput.value = "";
      updateFilter();
    }
  });

  searchInput.addEventListener("input", updateFilter);
  updateFilter();

  const prefetched = new Set();
  cards.forEach((card) => {
    const link = card.querySelector("a");
    if (!link) {
      return;
    }

    const prefetch = () => {
      if (prefetched.has(link.href)) {
        return;
      }

      const hint = document.createElement("link");
      hint.rel = "prefetch";
      hint.href = link.href;
      document.head.appendChild(hint);
      prefetched.add(link.href);
    };

    card.addEventListener("mouseenter", prefetch, { once: true });
    card.addEventListener("focusin", prefetch, { once: true });
  });
}

const playbackForm = document.querySelector("[data-playback-form]");

if (playbackForm instanceof HTMLFormElement) {
  const playbackInput = playbackForm.querySelector("[data-playback-input]");
  const editToggle = playbackForm.querySelector("[data-edit-toggle]");
  const saveButton = playbackForm.querySelector("[data-save-button]");

  if (
    playbackInput instanceof HTMLInputElement &&
    editToggle instanceof HTMLButtonElement &&
    saveButton instanceof HTMLButtonElement
  ) {
    let editing = false;

    const syncEditingState = () => {
      playbackForm.dataset.editing = editing ? "true" : "false";
      playbackInput.readOnly = !editing;
      editToggle.setAttribute("aria-pressed", editing ? "true" : "false");
      editToggle.classList.toggle("is-active", editing);
      saveButton.disabled = !editing;

      if (editing) {
        playbackInput.focus();
        playbackInput.setSelectionRange(
          playbackInput.value.length,
          playbackInput.value.length,
        );
      } else {
        playbackInput.blur();
      }
    };

    const openPlaybackUrl = () => {
      const targetUrl = playbackInput.value.trim();
      const trackingUrl = playbackForm.dataset.playbackOpenUrl;
      if (!targetUrl || !trackingUrl) {
        return;
      }
      window.open(trackingUrl, "_blank", "noopener,noreferrer");
    };

    editToggle.addEventListener("click", () => {
      editing = !editing;
      syncEditingState();
    });

    playbackInput.addEventListener("click", (event) => {
      if (editing) {
        return;
      }
      event.preventDefault();
      openPlaybackUrl();
    });

    playbackInput.addEventListener("keydown", (event) => {
      if (editing) {
        return;
      }
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openPlaybackUrl();
      }
    });

    playbackForm.addEventListener("submit", () => {
      editing = false;
    });

    syncEditingState();
  }
}

const episodesPanel = document.querySelector("[data-episodes-panel]");

if (episodesPanel instanceof HTMLElement) {
  const configToggle = episodesPanel.querySelector("[data-episodes-config-toggle]");
  const configForm = episodesPanel.querySelector("[data-episodes-config-form]");

  if (
    configToggle instanceof HTMLButtonElement &&
    configForm instanceof HTMLFormElement
  ) {
    const syncConfigState = (open) => {
      configForm.hidden = !open;
      configToggle.setAttribute("aria-expanded", open ? "true" : "false");
      configToggle.classList.toggle("is-active", open);
    };

    syncConfigState(false);
    configToggle.addEventListener("click", () => {
      syncConfigState(configForm.hidden);
    });
  }

  const batchToggle = episodesPanel.querySelector("[data-batch-mode-toggle]");
  const batchToolbar = episodesPanel.querySelector("[data-batch-toolbar]");
  const batchCount = episodesPanel.querySelector("[data-batch-count]");
  const batchMessage = episodesPanel.querySelector("[data-batch-message]");
  const batchMarkBtn = episodesPanel.querySelector("[data-batch-mark-watched]");
  const batchUnmarkBtn = episodesPanel.querySelector("[data-batch-mark-unwatched]");
  const localBatchUrl = episodesPanel.dataset.localBatchUrl || "";
  const bgmBatchUrl = episodesPanel.dataset.bgmBatchUrl || "";
  const episodeCards = Array.from(episodesPanel.querySelectorAll(".episode-card"));

  if (batchToggle instanceof HTMLButtonElement && batchToolbar instanceof HTMLElement && episodeCards.length) {
    let batchActive = false;
    let lastClickedIndex = -1;
    const selectedCards = new Set();

    const setBatchMsg = (text, state = "info") => {
      if (!(batchMessage instanceof HTMLElement)) return;
      batchMessage.hidden = !text;
      batchMessage.textContent = text;
      batchMessage.dataset.state = state;
    };

    const updateBatchUI = () => {
      const count = selectedCards.size;
      if (batchCount instanceof HTMLElement) {
        batchCount.textContent = String(count);
      }
      if (batchMarkBtn instanceof HTMLButtonElement) {
        batchMarkBtn.disabled = count === 0;
      }
      if (batchUnmarkBtn instanceof HTMLButtonElement) {
        batchUnmarkBtn.disabled = count === 0;
      }
      episodeCards.forEach((card) => {
        card.classList.toggle("episode-card--selected", selectedCards.has(card));
      });
    };

    const setBatchMode = (open) => {
      batchActive = open;
      episodesPanel.classList.toggle("episodes-panel--batch-mode", open);
      batchToolbar.hidden = !open;
      batchToggle.setAttribute("aria-pressed", open ? "true" : "false");
      batchToggle.classList.toggle("is-active", open);
      if (!open) {
        selectedCards.clear();
        lastClickedIndex = -1;
        setBatchMsg("");
        updateBatchUI();
      } else {
        updateBatchUI();
      }
    };

    const setBatchBusy = (busy) => {
      batchToolbar.querySelectorAll("button").forEach((btn) => {
        if (btn instanceof HTMLButtonElement) {
          btn.disabled = busy;
        }
      });
      if (!busy) {
        updateBatchUI();
      }
    };

    batchToggle.addEventListener("click", () => setBatchMode(!batchActive));
    episodesPanel.querySelector("[data-batch-exit]")?.addEventListener("click", () => setBatchMode(false));

    episodesPanel.querySelector("[data-batch-select-all]")?.addEventListener("click", () => {
      episodeCards.forEach((card) => selectedCards.add(card));
      updateBatchUI();
    });

    episodesPanel.querySelector("[data-batch-select-clear]")?.addEventListener("click", () => {
      selectedCards.clear();
      lastClickedIndex = -1;
      updateBatchUI();
    });

    episodesPanel.querySelector("[data-batch-select-unwatched]")?.addEventListener("click", () => {
      selectedCards.clear();
      episodeCards.forEach((card) => {
        const bgmWatched = card.querySelector("[data-bgm-watched-badge]") !== null;
        const localWatched = card.getAttribute("data-progress-completed") === "1";
        const isWatched = bgmBatchUrl ? bgmWatched : (localWatched || card.classList.contains("episode-card--watched"));
        if (!isWatched) {
          selectedCards.add(card);
        }
      });
      updateBatchUI();
      setBatchMsg(
        selectedCards.size > 0
          ? `已选中 ${selectedCards.size} 集未看剧集。`
          : "当前没有未看剧集。",
        "info",
      );
    });

    // Capture-phase click intercepts playback/navigation while in batch mode.
    episodesPanel.addEventListener(
      "click",
      (event) => {
        if (!batchActive) return;
        const target = event.target;
        if (!(target instanceof Element)) return;
        const card = target.closest(".episode-card");
        if (!(card instanceof HTMLElement) || !episodesPanel.contains(card)) return;
        event.preventDefault();
        event.stopPropagation();

        const index = episodeCards.indexOf(card);
        if (event.shiftKey && lastClickedIndex >= 0 && index >= 0) {
          const lo = Math.min(lastClickedIndex, index);
          const hi = Math.max(lastClickedIndex, index);
          const shouldSelect = !selectedCards.has(card);
          for (let i = lo; i <= hi; i += 1) {
            if (shouldSelect) {
              selectedCards.add(episodeCards[i]);
            } else {
              selectedCards.delete(episodeCards[i]);
            }
          }
        } else if (selectedCards.has(card)) {
          selectedCards.delete(card);
        } else {
          selectedCards.add(card);
        }
        lastClickedIndex = index;
        updateBatchUI();
      },
      { capture: true },
    );

    const submitBatch = async (watched) => {
      const cards = Array.from(selectedCards);
      if (!cards.length) return;
      const localNumbers = cards
        .map((card) => Number.parseInt(card.getAttribute("data-episode-number") || "0", 10))
        .filter((n) => Number.isFinite(n) && n > 0);
      const bgmNumbers = cards
        .map((card) => Number.parseInt(card.getAttribute("data-bgm-episode") || card.getAttribute("data-episode-number") || "0", 10))
        .filter((n) => Number.isFinite(n) && n > 0);

      setBatchBusy(true);
      setBatchMsg(
        watched
          ? `正在批量标记 ${cards.length} 集为已看…`
          : `正在批量取消 ${cards.length} 集的已看状态…`,
        "pending",
      );
      const notes = [];
      const errors = [];

      if (localBatchUrl && localNumbers.length) {
        try {
          const resp = await fetch(localBatchUrl, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ episode_numbers: localNumbers, completed: watched }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(data.error || `本地进度更新失败（HTTP ${resp.status}）`);
          }
          cards.forEach((card) => {
            card.setAttribute("data-progress-completed", watched ? "1" : "0");
            const label = card.querySelector("[data-progress-label]");
            if (label instanceof HTMLElement) {
              label.textContent = watched ? "已看完" : "";
              label.hidden = !watched;
            }
            const hasBgm = card.querySelector("[data-bgm-watched-badge]") !== null;
            const pct = watched || hasBgm ? 100 : 0;
            card.style.setProperty("--ep-progress", `${pct}%`);
            card.classList.toggle("episode-card--watched", pct >= 100);
            card.classList.toggle("episode-card--in-progress", false);
            card.classList.toggle("episode-card--unwatched", pct <= 0);
          });
          notes.push(`本地 ${data.episode_numbers.length} 集`);
        } catch (error) {
          errors.push(error.message || "本地进度更新失败");
        }
      }

      if (bgmBatchUrl && bgmNumbers.length) {
        try {
          const resp = await fetch(bgmBatchUrl, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mode: "selected",
              episode_numbers: bgmNumbers,
              status: watched ? 2 : 0,
            }),
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) {
            throw new Error(data.error || `Bangumi 同步失败（HTTP ${resp.status}）`);
          }
          if (typeof window.__animeVaultBangumiApplyState === "function") {
            window.__animeVaultBangumiApplyState(data.state);
          }
          notes.push(`Bangumi ${data.updated_count ?? bgmNumbers.length} 集`);
        } catch (error) {
          errors.push(error.message || "Bangumi 同步失败");
        }
      }

      setBatchBusy(false);
      if (errors.length) {
        const prefix = notes.length ? `已完成 ${notes.join("、")}，但部分失败：` : "";
        setBatchMsg(`${prefix}${errors.join("；")}`, "error");
        return;
      }
      setBatchMsg(
        `${watched ? "已标记已看" : "已取消已看"}：${notes.join("、")}。`,
        "success",
      );
      selectedCards.clear();
      lastClickedIndex = -1;
      updateBatchUI();
    };

    batchMarkBtn?.addEventListener("click", () => void submitBatch(true));
    batchUnmarkBtn?.addEventListener("click", () => void submitBatch(false));
  }
}

const supportedImageExtensions = new Set([
  "jpg",
  "jpeg",
  "png",
  "gif",
  "webp",
  "bmp",
  "svg",
  "avif",
]);

const imageUploads = document.querySelectorAll("[data-image-upload]");

imageUploads.forEach((upload) => {
  const dropzone = upload.querySelector("[data-upload-dropzone]");
  const input = upload.querySelector("[data-upload-input]");
  const fileStatus = upload.querySelector("[data-upload-file]");
  const preview = upload.querySelector("[data-upload-preview]");
  const previewImage = upload.querySelector("[data-upload-preview-image]");

  if (
    !(dropzone instanceof HTMLElement) ||
    !(input instanceof HTMLInputElement) ||
    !(fileStatus instanceof HTMLElement) ||
    !(preview instanceof HTMLElement) ||
    !(previewImage instanceof HTMLImageElement)
  ) {
    return;
  }

  let previewUrl = "";

  const revokePreview = () => {
    if (!previewUrl) {
      return;
    }
    URL.revokeObjectURL(previewUrl);
    previewUrl = "";
  };

  const clearPreview = () => {
    revokePreview();
    preview.hidden = true;
    previewImage.removeAttribute("src");
  };

  const isSupportedImage = (file) => {
    const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
    return supportedImageExtensions.has(extension);
  };

  const syncSelectedFile = (file) => {
    if (!file) {
      fileStatus.textContent = "未选择文件";
      dropzone.dataset.state = "idle";
      clearPreview();
      return;
    }

    if (!isSupportedImage(file)) {
      input.value = "";
      fileStatus.textContent = "文件格式不支持，请选择常见图片格式。";
      dropzone.dataset.state = "error";
      clearPreview();
      return;
    }

    fileStatus.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB`;
    dropzone.dataset.state = "selected";
    revokePreview();
    previewUrl = URL.createObjectURL(file);
    previewImage.src = previewUrl;
    preview.hidden = false;
  };

  const applyFiles = (fileList) => {
    const [file] = Array.from(fileList);
    if (!file) {
      syncSelectedFile(null);
      return;
    }

    if (typeof DataTransfer === "function") {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      input.files = transfer.files;
    }

    syncSelectedFile(file);
  };

  input.addEventListener("change", () => {
    applyFiles(input.files ?? []);
  });

  ["dragenter", "dragover"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.dataset.dragging = "true";
    });
  });

  ["dragleave", "dragend", "drop"].forEach((eventName) => {
    dropzone.addEventListener(eventName, () => {
      dropzone.dataset.dragging = "false";
    });
  });

  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    applyFiles(event.dataTransfer?.files ?? []);
  });

  window.addEventListener("beforeunload", revokePreview);
  syncSelectedFile(input.files?.[0] ?? null);
});


const syncResourceTypeControls = (form) => {
  const controls = Array.from(form.querySelectorAll("[data-resource-type]"));
  if (!controls.length) {
    return;
  }

  const sync = () => {
    const selected = controls.find((control) =>
      control instanceof HTMLInputElement && control.checked
    );
    const linkSelected = selected instanceof HTMLInputElement && selected.value === "link";
    const playlistSelected = selected instanceof HTMLInputElement && selected.value === "playlist";
    const urlListSelected = selected instanceof HTMLInputElement && selected.value === "url_list";
    form.querySelectorAll("[data-resource-link]").forEach((field) => {
      field.hidden = playlistSelected || urlListSelected;
    });
    form.querySelectorAll("[data-resource-playlist]").forEach((field) => {
      field.hidden = !playlistSelected;
    });
    form.querySelectorAll("[data-resource-url-list]").forEach((field) => {
      field.hidden = !urlListSelected;
    });
    form.querySelectorAll("[data-resource-import-offset]").forEach((field) => {
      field.hidden = !(linkSelected || playlistSelected || urlListSelected);
    });
  };

  controls.forEach((control) => control.addEventListener("change", sync));
  sync();
};

document.querySelectorAll("form").forEach((form) => syncResourceTypeControls(form));

document.querySelectorAll("[data-playlist-dropzone]").forEach((dropzone) => {
  const input = dropzone.querySelector("[data-playlist-input]");
  const status = dropzone.querySelector("[data-playlist-status]");
  if (!(input instanceof HTMLInputElement) || !(status instanceof HTMLElement)) {
    return;
  }

  const applyFile = (file) => {
    if (!file) {
      return;
    }
    if (!file.name.toLowerCase().endsWith(".m3u8")) {
      input.value = "";
      status.textContent = "文件格式不支持，请选择 .m3u8 文件。";
      dropzone.dataset.state = "error";
      return;
    }
    status.textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KB`;
    dropzone.dataset.state = "selected";
  };

  input.addEventListener("change", () => applyFile(input.files?.[0]));
  ["dragenter", "dragover"].forEach((eventName) => {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.dataset.dragging = "true";
    });
  });
  ["dragleave", "dragend", "drop"].forEach((eventName) => {
    dropzone.addEventListener(eventName, () => {
      dropzone.dataset.dragging = "false";
    });
  });
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    const file = event.dataTransfer?.files?.[0];
    if (!file) {
      return;
    }
    if (typeof DataTransfer === "function") {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      input.files = transfer.files;
    }
    applyFile(file);
  });
});


const syncPlaybackModeControls = (container) => {
  const modeControls = Array.from(container.querySelectorAll("[data-playback-mode]"));
  if (!modeControls.length) {
    return;
  }

  const getMode = () => {
    const checkedRadio = modeControls.find((control) => control instanceof HTMLInputElement && control.type === "radio" && control.checked);
    if (checkedRadio instanceof HTMLInputElement) {
      return checkedRadio.value;
    }
    const select = modeControls.find((control) => control instanceof HTMLSelectElement);
    if (select instanceof HTMLSelectElement) {
      return select.value;
    }
    return "online";
  };

  const sync = () => {
    const localMode = getMode() === "local";
    container.querySelectorAll("[data-online-config]").forEach((field) => {
      field.hidden = localMode;
    });
    container.querySelectorAll("[data-local-config]").forEach((field) => {
      field.hidden = !localMode;
    });
  };

  modeControls.forEach((control) => control.addEventListener("change", sync));
  sync();
};

document.querySelectorAll("form").forEach((form) => syncPlaybackModeControls(form));

const localPlayer = document.querySelector("[data-local-player], [data-playlist-player]");

if (localPlayer instanceof HTMLElement) {
  const video = localPlayer.querySelector("[data-local-video]");
  const stage = localPlayer.querySelector("[data-local-player-stage]");
  const title = localPlayer.querySelector("[data-local-player-title]");
  const lastPlayedValue = document.querySelector("[data-last-played-value]");
  const episodeLinks = Array.from(document.querySelectorAll("[data-local-episode]"));
  const toggleButtons = Array.from(localPlayer.querySelectorAll("[data-player-toggle]"));
  const seekInput = localPlayer.querySelector("[data-player-seek]");
  const currentTimeText = localPlayer.querySelector("[data-player-current]");
  const durationText = localPlayer.querySelector("[data-player-duration]");
  const volumeInput = localPlayer.querySelector("[data-player-volume]");
  const muteButton = localPlayer.querySelector("[data-player-mute]");
  const speedSelect = localPlayer.querySelector("[data-player-speed]");
  const fullscreenButton = localPlayer.querySelector("[data-player-fullscreen]");
  const prevButton = localPlayer.querySelector("[data-player-prev]");
  const nextButton = localPlayer.querySelector("[data-player-next]");
  const seekButtons = Array.from(localPlayer.querySelectorAll("[data-player-seek-offset]"));
  const mpvLink = localPlayer.querySelector("[data-mpv-link]");

  if (video instanceof HTMLVideoElement) {
    const formatTime = (seconds) => {
      if (!Number.isFinite(seconds) || seconds <= 0) {
        return "00:00";
      }
      const wholeSeconds = Math.floor(seconds);
      const hours = Math.floor(wholeSeconds / 3600);
      const minutes = Math.floor((wholeSeconds % 3600) / 60);
      const secs = wholeSeconds % 60;
      const paddedMinutes = String(minutes).padStart(2, "0");
      const paddedSeconds = String(secs).padStart(2, "0");
      return hours > 0
        ? `${hours}:${paddedMinutes}:${paddedSeconds}`
        : `${paddedMinutes}:${paddedSeconds}`;
    };

    const setRangeProgress = (input, value) => {
      if (input instanceof HTMLInputElement) {
        input.style.setProperty("--progress", `${Math.max(0, Math.min(1, value)) * 100}%`);
      }
    };

    const activeEpisodeIndex = () => episodeLinks.findIndex((link) =>
      link.classList.contains("episode-card--active"),
    );

    const activeEpisodeLink = () => {
      const activeIndex = activeEpisodeIndex();
      const activeLink = episodeLinks[activeIndex];
      return activeLink instanceof HTMLAnchorElement ? activeLink : null;
    };

    const parseProgressNumber = (value) => {
      const number = Number(value);
      return Number.isFinite(number) && number > 0 ? number : 0;
    };

    const readLinkProgress = (link) => ({
      position: parseProgressNumber(link.dataset.progressPosition),
      duration: parseProgressNumber(link.dataset.progressDuration),
      completed: link.dataset.progressCompleted === "1",
    });

    const progressLabelFor = (position, completed) => {
      if (completed) {
        return "已看完";
      }
      if (position > 0) {
        return `看到 ${formatTime(position)}`;
      }
      return "";
    };

    const writeLinkProgress = (link, position, duration, completed) => {
      link.dataset.progressPosition = String(Math.max(0, position));
      link.dataset.progressDuration = String(Math.max(0, duration));
      link.dataset.progressCompleted = completed ? "1" : "0";
      const progressLabel = link.querySelector("[data-progress-label]");
      if (progressLabel instanceof HTMLElement) {
        const labelText = progressLabelFor(position, completed);
        progressLabel.textContent = labelText;
        progressLabel.hidden = !labelText;
      }
      const hasBgm = link.querySelector("[data-bgm-watched-badge]") !== null;
      let pct = 0;
      if (completed || hasBgm) {
        pct = 100;
      } else if (duration > 0 && position > 0) {
        pct = Math.max(1, Math.min(99, Math.round((position / duration) * 100)));
      }
      link.style.setProperty("--ep-progress", `${pct}%`);
      link.classList.toggle("episode-card--watched", pct >= 100);
      link.classList.toggle("episode-card--in-progress", pct > 0 && pct < 100);
      link.classList.toggle("episode-card--unwatched", pct <= 0);
    };

    const syncEpisodeButtons = () => {
      const activeIndex = activeEpisodeIndex();
      if (prevButton instanceof HTMLButtonElement) {
        prevButton.disabled = activeIndex <= 0;
      }
      if (nextButton instanceof HTMLButtonElement) {
        nextButton.disabled = episodeLinks.length === 0 || activeIndex >= episodeLinks.length - 1;
      }
    };

    const syncPlaybackButtons = () => {
      const playing = !video.paused && !video.ended;
      toggleButtons.forEach((button) => {
        if (!(button instanceof HTMLButtonElement)) {
          return;
        }
        button.setAttribute("aria-label", playing ? "暂停" : "播放");
      });
      localPlayer.dataset.playing = playing ? "true" : "false";
      showPlayerControls({ persistent: !playing });
    };

    const syncTime = () => {
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      const progress = duration > 0 ? video.currentTime / duration : 0;
      if (currentTimeText instanceof HTMLElement) {
        currentTimeText.textContent = formatTime(video.currentTime);
      }
      if (durationText instanceof HTMLElement) {
        durationText.textContent = formatTime(duration);
      }
      if (seekInput instanceof HTMLInputElement) {
        seekInput.value = String(Math.round(progress * Number(seekInput.max || 1000)));
        setRangeProgress(seekInput, progress);
      }
    };

    const syncVolume = () => {
      const volume = video.muted ? 0 : video.volume;
      if (volumeInput instanceof HTMLInputElement) {
        volumeInput.value = String(volume);
        setRangeProgress(volumeInput, volume);
      }
      const muted = volume === 0;
      localPlayer.dataset.muted = muted ? "true" : "false";
      if (muteButton instanceof HTMLButtonElement) {
        muteButton.setAttribute("aria-label", muted ? "取消静音" : "静音");
      }
    };

    let controlsHideTimer = 0;

    const setControlsVisible = (visible) => {
      localPlayer.dataset.controlsVisible = visible ? "true" : "false";
    };

    const queueControlsHide = () => {
      window.clearTimeout(controlsHideTimer);
      if (video.paused || video.ended) {
        setControlsVisible(true);
        return;
      }
      controlsHideTimer = window.setTimeout(() => {
        setControlsVisible(false);
      }, 2200);
    };

    const showPlayerControls = ({ persistent = false } = {}) => {
      window.clearTimeout(controlsHideTimer);
      setControlsVisible(true);
      if (!persistent) {
        queueControlsHide();
      }
    };

    const progressUrl = localPlayer.dataset.progressUrl || "";
    const storageKey = localPlayer.dataset.storageKey || "";
    let pendingResumeTime = null;
    let saveProgressTimer = 0;
    let lastSavedAt = 0;
    let currentEpisodeLoaded = false;
    let watchedSeconds = 0;
    let lastPlaybackSample = null;

    const AUTO_COMPLETE_RATIO = 0.85;
    let autoCompletedEpisodeKey = "";

    const normalizedProgress = (completed = false) => {
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      let position = Number.isFinite(video.currentTime) ? video.currentTime : 0;
      const reachedEnd = completed || (duration > 0 && position >= Math.max(0, duration - 2));
      const reachedThreshold = duration > 0 && (position / duration) >= AUTO_COMPLETE_RATIO;
      const finished = reachedEnd || reachedThreshold;
      if (reachedEnd && duration > 0) {
        position = duration;
      }
      return { position, duration, completed: finished, reachedEnd };
    };

    const persistProgress = ({ completed = false, immediate = false } = {}) => {
      const link = activeEpisodeLink();
      const episodeNumber = link
        ? (link.getAttribute("data-episode-number") || "")
        : (localPlayer.dataset.episodeNumber || "");

      // Fallback to localStorage only when no backend progress URL is configured.
      if (!progressUrl) {
        if (!storageKey || (!currentEpisodeLoaded && !completed)) {
          return;
        }
        try {
          if (completed) {
            localStorage.removeItem(storageKey);
          } else if (Number.isFinite(video.currentTime)) {
            localStorage.setItem(storageKey, String(video.currentTime));
          }
        } catch {
          // 忽略隐私模式下 localStorage 不可用的情况
        }
        return;
      }

      if (!episodeNumber) {
        return;
      }
      if (!currentEpisodeLoaded && !completed) {
        return;
      }

      const progress = normalizedProgress(completed);
      const episodeKey = `${progressUrl}#${episodeNumber}`;
      const crossedAutoComplete = progress.completed && autoCompletedEpisodeKey !== episodeKey;
      if (progress.completed) {
        autoCompletedEpisodeKey = episodeKey;
      }
      if (link) {
        writeLinkProgress(link, progress.position, progress.duration, progress.completed);
      }
      if (storageKey) {
        try {
          if (progress.reachedEnd) {
            localStorage.removeItem(storageKey);
          } else if (Number.isFinite(progress.position) && progress.position > 0) {
            localStorage.setItem(storageKey, String(progress.position));
          }
        } catch {
          // 忽略隐私模式下 localStorage 不可用的情况
        }
      }
      window.clearTimeout(saveProgressTimer);

      const body = new URLSearchParams({
        episode_number: episodeNumber,
        position_seconds: progress.position.toFixed(3),
        duration_seconds: progress.duration.toFixed(3),
        watched_seconds: watchedSeconds.toFixed(3),
        completed: progress.completed ? "1" : "0",
      });

      const send = () => {
        lastSavedAt = Date.now();
        fetch(progressUrl, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body,
          keepalive: true,
        }).catch(() => {});
      };

      if (immediate || crossedAutoComplete) {
        send();
        return;
      }

      const elapsed = Date.now() - lastSavedAt;
      if (elapsed >= 5000) {
        send();
        return;
      }
      saveProgressTimer = window.setTimeout(send, Math.max(800, 5000 - elapsed));
    };

    const resumeTimeFor = (link) => {
      const progress = readLinkProgress(link);
      if (progress.completed) {
        return 0;
      }
      const duration = progress.duration || 0;
      if (duration > 0 && duration - progress.position <= 5) {
        return 0;
      }
      return progress.position > 3 ? progress.position : 0;
    };

    const applyPendingResume = () => {
      if (pendingResumeTime === null) {
        return;
      }
      const resumeTime = pendingResumeTime;
      pendingResumeTime = null;
      const duration = Number.isFinite(video.duration) ? video.duration : 0;
      if (resumeTime > 0 && duration > 0) {
        video.currentTime = Math.min(resumeTime, Math.max(0, duration - 2));
      }
      syncTime();
    };

    const playEpisode = (link, options = {}) => {
      persistProgress({ immediate: true });
      const episodeNumber = link.getAttribute("data-episode-number") || "";
      const episodeTitle = link.getAttribute("data-episode-title") || `第 ${episodeNumber} 集`;
      episodeLinks.forEach((item) => item.classList.remove("episode-card--active"));
      link.classList.add("episode-card--active");
      if (title instanceof HTMLElement) {
        title.textContent = episodeTitle;
      }
      if (lastPlayedValue instanceof HTMLElement) {
        lastPlayedValue.textContent = episodeNumber || "未播放";
      }
      if (mpvLink instanceof HTMLAnchorElement) {
        mpvLink.href = link.href.replace("/local-episode/", "/mpv-playlist/");
        mpvLink.hidden = false;
      }
      localPlayer.hidden = false;
      pendingResumeTime = options.resume === false ? null : resumeTimeFor(link);
      currentEpisodeLoaded = false;
      lastPlaybackSample = null;
      video.src = link.href;
      video.load();
      syncEpisodeButtons();
      syncTime();
      showPlayerControls();
      video.play().catch(() => {});
      if (stage instanceof HTMLElement) {
        stage.focus({ preventScroll: true });
      }
      if (options.scroll !== false) {
        localPlayer.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    };

    const togglePlayback = () => {
      if (!video.currentSrc && episodeLinks[0] instanceof HTMLAnchorElement) {
        playEpisode(episodeLinks[0]);
        return;
      }
      if (video.paused || video.ended) {
        video.play().catch(() => {});
      } else {
        video.pause();
      }
    };

    const playRelativeEpisode = (offset) => {
      const activeIndex = activeEpisodeIndex();
      const targetIndex = activeIndex === -1 && offset > 0 ? 0 : activeIndex + offset;
      const targetLink = episodeLinks[targetIndex];
      if (targetLink instanceof HTMLAnchorElement) {
        playEpisode(targetLink, { scroll: false });
      }
    };

    episodeLinks.forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        playEpisode(link);
      });
    });

    toggleButtons.forEach((button) => {
      button.addEventListener("click", togglePlayback);
    });

    video.addEventListener("click", togglePlayback);
    video.addEventListener("dblclick", () => {
      fullscreenButton?.click();
    });

    if (mpvLink instanceof HTMLAnchorElement) {
      mpvLink.addEventListener("click", (event) => {
        if (mpvLink.hidden || mpvLink.getAttribute("href") === "#") {
          event.preventDefault();
        }
      });
    }

    if (seekInput instanceof HTMLInputElement) {
      seekInput.addEventListener("input", () => {
        const duration = Number.isFinite(video.duration) ? video.duration : 0;
        const max = Number(seekInput.max || 1000);
        const ratio = max > 0 ? Number(seekInput.value) / max : 0;
        if (duration > 0) {
          video.currentTime = ratio * duration;
        }
        setRangeProgress(seekInput, ratio);
      });
    }

    if (volumeInput instanceof HTMLInputElement) {
      volumeInput.addEventListener("input", () => {
        const volume = Number(volumeInput.value);
        video.volume = Math.max(0, Math.min(1, volume));
        video.muted = video.volume === 0;
        syncVolume();
      });
    }

    if (muteButton instanceof HTMLButtonElement) {
      muteButton.addEventListener("click", () => {
        if (video.muted || video.volume === 0) {
          video.muted = false;
          if (video.volume === 0) {
            video.volume = 0.8;
          }
        } else {
          video.muted = true;
        }
        syncVolume();
      });
    }

    if (speedSelect instanceof HTMLSelectElement) {
      speedSelect.addEventListener("change", () => {
        video.playbackRate = Number(speedSelect.value) || 1;
      });
    }

    const seekBy = (offsetSeconds) => {
      if (!Number.isFinite(offsetSeconds)) {
        return;
      }
      const current = Number.isFinite(video.currentTime) ? video.currentTime : 0;
      const hasDuration = Number.isFinite(video.duration) && video.duration > 0;
      const maxTime = hasDuration ? video.duration : Number.POSITIVE_INFINITY;
      video.currentTime = Math.max(0, Math.min(maxTime, current + offsetSeconds));
      syncTime();
      persistProgress();
      showPlayerControls();
    };

    if (prevButton instanceof HTMLButtonElement) {
      prevButton.addEventListener("click", () => playRelativeEpisode(-1));
    }

    if (nextButton instanceof HTMLButtonElement) {
      nextButton.addEventListener("click", () => playRelativeEpisode(1));
    }

    seekButtons.forEach((button) => {
      if (!(button instanceof HTMLButtonElement)) {
        return;
      }
      button.addEventListener("click", () => {
        const offset = Number(button.getAttribute("data-player-seek-offset"));
        seekBy(offset);
      });
    });

    if (fullscreenButton instanceof HTMLButtonElement && stage instanceof HTMLElement) {
      const syncFullscreenState = () => {
        const isFullscreen = document.fullscreenElement === stage;
        localPlayer.dataset.fullscreen = isFullscreen ? "true" : "false";
        fullscreenButton.setAttribute("aria-label", isFullscreen ? "退出全屏" : "全屏");
      };
      document.addEventListener("fullscreenchange", syncFullscreenState);
      syncFullscreenState();

      fullscreenButton.addEventListener("click", () => {
        if (document.fullscreenElement) {
          document.exitFullscreen?.();
          return;
        }
        if (stage.requestFullscreen) {
          stage.requestFullscreen().catch(() => {});
        } else if (typeof video.webkitEnterFullscreen === "function") {
          video.webkitEnterFullscreen();
        }
      });
    }

    if (stage instanceof HTMLElement) {
      ["mousemove", "pointermove", "focusin"].forEach((eventName) => {
        stage.addEventListener(eventName, () => showPlayerControls());
      });
      stage.addEventListener("touchstart", () => showPlayerControls(), { passive: true });
      stage.addEventListener("mouseleave", () => queueControlsHide());
      stage.addEventListener("keydown", (event) => {
        const activeElement = document.activeElement;
        if (activeElement instanceof HTMLInputElement || activeElement instanceof HTMLSelectElement) {
          return;
        }
        showPlayerControls();
        if (event.key === " " || event.key.toLowerCase() === "k") {
          event.preventDefault();
          togglePlayback();
        } else if (event.key === "ArrowLeft") {
          event.preventDefault();
          seekBy(-5);
        } else if (event.key === "ArrowRight") {
          event.preventDefault();
          seekBy(5);
        } else if (event.key.toLowerCase() === "f") {
          event.preventDefault();
          fullscreenButton?.click();
        } else if (event.key.toLowerCase() === "m") {
          event.preventDefault();
          video.muted = !video.muted;
          syncVolume();
        }
      });
    }

    video.addEventListener("loadedmetadata", () => {
      currentEpisodeLoaded = true;
      applyPendingResume();
      syncTime();
    });
    video.addEventListener("timeupdate", () => {
      if (!video.paused && !video.seeking && Number.isFinite(video.currentTime)) {
        if (lastPlaybackSample !== null) {
          const delta = video.currentTime - lastPlaybackSample;
          if (delta > 0 && delta <= 4) {
            watchedSeconds += delta;
          }
        }
        lastPlaybackSample = video.currentTime;
      }
      syncTime();
      persistProgress();
    });
    video.addEventListener("durationchange", syncTime);
    video.addEventListener("play", () => {
      lastPlaybackSample = Number.isFinite(video.currentTime) ? video.currentTime : null;
      syncPlaybackButtons();
    });
    video.addEventListener("pause", () => {
      lastPlaybackSample = null;
      syncPlaybackButtons();
      persistProgress({ immediate: true });
    });
    video.addEventListener("seeking", () => {
      lastPlaybackSample = null;
    });
    video.addEventListener("seeked", () => {
      lastPlaybackSample = Number.isFinite(video.currentTime) ? video.currentTime : null;
      persistProgress({ immediate: true });
    });
    video.addEventListener("volumechange", syncVolume);
    video.addEventListener("ratechange", () => {
      if (speedSelect instanceof HTMLSelectElement) {
        speedSelect.value = String(video.playbackRate);
      }
    });

    video.addEventListener("ended", () => {
      persistProgress({ completed: true, immediate: true });
      const activeIndex = activeEpisodeIndex();
      const nextLink = episodeLinks[activeIndex + 1];
      if (nextLink instanceof HTMLAnchorElement) {
        playEpisode(nextLink, { scroll: false });
      } else {
        syncPlaybackButtons();
      }
    });

    window.addEventListener("beforeunload", () => {
      persistProgress({ immediate: true });
    });

    const initialLink = activeEpisodeLink();
    if (initialLink) {
      pendingResumeTime = resumeTimeFor(initialLink);
    } else {
      const serverPos = parseProgressNumber(localPlayer.dataset.resumePosition);
      const serverDur = parseProgressNumber(localPlayer.dataset.resumeDuration);
      const serverDone = localPlayer.dataset.resumeCompleted === "1";
      if (!serverDone && serverPos > 3 && !(serverDur > 0 && serverDur - serverPos <= 5)) {
        pendingResumeTime = serverPos;
      } else if (!serverDone && storageKey) {
        try {
          const savedPosition = Number.parseFloat(localStorage.getItem(storageKey) || "");
          if (Number.isFinite(savedPosition) && savedPosition > 3) {
            pendingResumeTime = savedPosition;
          }
        } catch {
          // 忽略 localStorage 读取异常
        }
      }
    }
    if (pendingResumeTime !== null && video.readyState >= 1) {
      currentEpisodeLoaded = true;
      applyPendingResume();
    }

    syncEpisodeButtons();
    syncPlaybackButtons();
    syncTime();
    syncVolume();
  }
}
