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
  const geminiPromptInput = document.getElementById("geminiPromptInput");
  const sendGeminiBtn = document.getElementById("sendGeminiBtn");
  const readGeminiBtn = document.getElementById("readGeminiBtn");
  const geminiOutput = document.getElementById("geminiOutput");
  const serverMessagesContainer = document.getElementById("serverMessagesContainer");
  const readServerBtn = document.getElementById("readServerBtn");
  const clearMessagesBtn = document.getElementById("clearMessagesBtn");

  let inputDirty = false;
  let activePopupStreamId = null;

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

    const cfCount = status.codeforcesTabsCount ?? 0;
    const geminiCount = status.geminiTabsCount ?? 0;
    cfTabsText.textContent = `CF: ${cfCount} | Gemini: ${geminiCount}`;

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
    renderServerMessages(status.serverMessages || []);
  }

  function renderServerMessages(messages) {
    serverMessagesContainer.textContent = "";
    if (!Array.isArray(messages) || messages.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No messages from Python server yet.";
      serverMessagesContainer.appendChild(empty);
      return;
    }

    for (const msg of messages) {
      const item = document.createElement("div");
      item.className = "log-item";

      const meta = document.createElement("div");
      meta.className = "log-meta";

      const sender = document.createElement("span");
      sender.textContent = msg.sender || "python";
      const time = document.createElement("span");
      time.textContent = msg.ts ? formatTime(msg.ts * 1000) : "";
      meta.appendChild(sender);
      meta.appendChild(time);

      const body = document.createElement("div");
      body.className = "server-msg-text";
      body.textContent = msg.text || "";

      item.appendChild(meta);
      item.appendChild(body);
      serverMessagesContainer.appendChild(item);
    }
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
    if (
      message &&
      message.type === "GEMINI_POPUP_STREAM" &&
      message.streamId === activePopupStreamId
    ) {
      if (message.event === "chunk" || message.event === "done") {
        geminiOutput.className = "gemini-output";
        geminiOutput.textContent = message.text || "";
        geminiOutput.scrollTop = geminiOutput.scrollHeight;
        if (message.event === "done") {
          sendGeminiBtn.disabled = false;
          sendGeminiBtn.textContent = "Send";
        }
      } else if (message.event === "error") {
        geminiOutput.className = "gemini-output";
        geminiOutput.textContent = `Error: ${message.error || "Unknown error"}`;
        sendGeminiBtn.disabled = false;
        sendGeminiBtn.textContent = "Send";
      }
    }
  });

  async function sendGeminiPrompt() {
    const prompt = geminiPromptInput.value.trim();
    if (!prompt) return;
    sendGeminiBtn.disabled = true;
    sendGeminiBtn.textContent = "...";
    geminiOutput.className = "gemini-output";
    geminiOutput.textContent = "Waiting for Gemini...";

    const res = await sendRuntimeMessage({
      type: "GEMINI_POPUP_CHAT",
      prompt,
    });
    if (!res || !res.ok) {
      geminiOutput.textContent = `Error: ${(res && res.error) || "Failed to send"}`;
      sendGeminiBtn.disabled = false;
      sendGeminiBtn.textContent = "Send";
      return;
    }
    activePopupStreamId = res.streamId;
    geminiPromptInput.value = "";
  }

  sendGeminiBtn.addEventListener("click", sendGeminiPrompt);
  geminiPromptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      sendGeminiPrompt();
    }
  });

  readGeminiBtn.addEventListener("click", async () => {
    readGeminiBtn.disabled = true;
    try {
      const res = await sendRuntimeMessage({ type: "GEMINI_POPUP_READ" });
      geminiOutput.className = "gemini-output";
      if (!res || !res.ok) {
        geminiOutput.textContent = `Error: ${(res && res.error) || "Could not read chat"}`;
        return;
      }
      const msgs = res.messages || [];
      if (msgs.length === 0) {
        geminiOutput.textContent = "No messages found in the active Gemini tab.";
        return;
      }
      geminiOutput.textContent = msgs
        .map((m) => `[${(m.role || "unknown").toUpperCase()}]: ${m.text}`)
        .join("\n\n");
    } finally {
      readGeminiBtn.disabled = false;
    }
  });

  readServerBtn.addEventListener("click", async () => {
    readServerBtn.disabled = true;
    try {
      const res = await sendRuntimeMessage({ type: "READ_SERVER_MESSAGES" });
      if (res && res.status) {
        renderStatus(res.status);
      }
    } finally {
      readServerBtn.disabled = false;
    }
  });

  clearMessagesBtn.addEventListener("click", async () => {
    const status = await sendRuntimeMessage({ type: "CLEAR_SERVER_MESSAGES" });
    renderStatus(status);
  });

  refreshStatus();
})();
