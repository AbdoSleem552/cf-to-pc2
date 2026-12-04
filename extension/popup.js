(function () {
  "use strict";

  const statusBadge = document.getElementById("statusBadge");
  const wsUrlInput = document.getElementById("wsUrlInput");
  const autoConnectInput = document.getElementById("autoConnectInput");
  const saveBtn = document.getElementById("saveBtn");
  const disconnectBtn = document.getElementById("disconnectBtn");
  const cfTabsText = document.getElementById("cfTabsText");
  const errorText = document.getElementById("errorText");
  const logsContainer = document.getElementById("logsContainer");
  const clearLogsBtn = document.getElementById("clearLogsBtn");
  const testBtn = document.getElementById("testBtn");

  let inputDirty = false;

  wsUrlInput.addEventListener("input", () => {
    inputDirty = true;
  });

  function formatTime(ts) {
    try {
      return new Date(ts).toLocaleTimeString();
    } catch {
      return "";
    }
  }

  function renderLogs(logs) {
    logsContainer.textContent = "";
    if (!Array.isArray(logs) || logs.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No requests yet. Waiting for Python app...";
      logsContainer.appendChild(empty);
      return;
    }

    for (const log of logs) {
      const item = document.createElement("div");
      item.className = "log-item";

      const top = document.createElement("div");
      top.className = "log-top";

      const method = document.createElement("span");
      method.className = "log-method";
      method.textContent = log.method || "GET";

      const status = document.createElement("span");
      status.className = `log-status ${log.ok ? "ok" : "err"}`;
      status.textContent = log.status ? `HTTP ${log.status}` : "ERR";

      top.appendChild(method);
      top.appendChild(status);

      const endpoint = document.createElement("div");
      endpoint.className = "log-endpoint";
      endpoint.title = log.endpoint || "";
      endpoint.textContent = log.endpoint || "";

      const meta = document.createElement("div");
      meta.className = "log-meta";

      const leftMeta = document.createElement("span");
      leftMeta.textContent = `${formatTime(log.ts)} • ${log.executedIn || "bg"}`;

      const rightMeta = document.createElement("span");
      rightMeta.textContent =
        log.error ? log.error : `${log.durationMs ?? 0} ms`;
      rightMeta.title = log.error || "";

      meta.appendChild(leftMeta);
      meta.appendChild(rightMeta);

      item.appendChild(top);
      item.appendChild(endpoint);
      item.appendChild(meta);

      logsContainer.appendChild(item);
    }
  }

  function renderStatus(status) {
    if (!status) return;

    const state = status.connectionState || "disconnected";
    statusBadge.className = `badge badge-${state}`;
    statusBadge.textContent =
      state === "connected"
        ? "Connected"
        : state === "connecting"
        ? "Connecting"
        : "Disconnected";

    if (!inputDirty && status.wsUrl) {
      wsUrlInput.value = status.wsUrl;
    }
    autoConnectInput.checked = Boolean(status.autoConnect);

    const tabsCount = status.codeforcesTabsCount ?? 0;
    cfTabsText.textContent =
      tabsCount > 0
        ? `CF tabs: ${tabsCount} (same-origin)`
        : "CF tabs: 0 (bg fallback)";

    if (status.lastError) {
      errorText.className = "error-text";
      errorText.textContent = status.lastError;
      errorText.title = status.lastError;
    } else if (state === "disconnected" && status.autoConnect) {
      errorText.className = "error-text muted";
      errorText.textContent = "Waiting for Python (retrying 3.5s)";
      errorText.title = "Retrying connection every 3.5 seconds";
    } else {
      errorText.className = "error-text";
      errorText.textContent = "";
      errorText.title = "";
    }

    renderLogs(status.recentLogs || []);
  }

  async function sendRuntimeMessage(payload) {
    return await chrome.runtime.sendMessage(payload);
  }

  async function refreshStatus() {
    const status = await sendRuntimeMessage({ type: "GET_STATUS" });
    renderStatus(status);
  }

  saveBtn.addEventListener("click", async () => {
    inputDirty = false;
    const status = await sendRuntimeMessage({
      type: "SET_CONFIG",
      wsUrl: wsUrlInput.value.trim(),
      autoConnect: autoConnectInput.checked,
    });
    if (!autoConnectInput.checked) {
      const reconnected = await sendRuntimeMessage({ type: "RECONNECT" });
      renderStatus(reconnected);
      return;
    }
    renderStatus(status);
  });

  disconnectBtn.addEventListener("click", async () => {
    const status = await sendRuntimeMessage({ type: "DISCONNECT" });
    renderStatus(status);
  });

  clearLogsBtn.addEventListener("click", async () => {
    const status = await sendRuntimeMessage({ type: "CLEAR_LOGS" });
    renderStatus(status);
  });

  testBtn.addEventListener("click", async () => {
    testBtn.disabled = true;
    testBtn.textContent = "Testing...";
    try {
      const res = await sendRuntimeMessage({
        type: "TEST_REQUEST",
        command: {
          endpoint: "/api/user.info?handles=tourist",
          method: "GET",
        },
      });
      if (res && res.status) {
        renderStatus(res.status);
      }
    } finally {
      testBtn.disabled = false;
      testBtn.textContent = "Test CF";
    }
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (message && message.type === "STATUS_UPDATE" && message.status) {
      renderStatus(message.status);
    }
  });

  refreshStatus();
})();
