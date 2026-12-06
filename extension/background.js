importScripts("request_utils.js");

const DEFAULT_WS_URL = "ws://127.0.0.1:8765/ws";
const KEEPALIVE_ALARM_NAME = "cf_bridge_keepalive";
const HEARTBEAT_INTERVAL_MS = 20000;
const RECONNECT_INTERVAL_MS = 3500;
const PROBE_TIMEOUT_MS = 2000;
const MAX_LOGS = 25;
const MAX_SERVER_MESSAGES = 50;

let ws = null;
let connectionState = "disconnected"; // "disconnected" | "connecting" | "connected"
let wsUrl = DEFAULT_WS_URL;
let autoConnect = true;
let lastError = null;
let connectedAt = null;
let reconnectTimer = null;
let heartbeatTimer = null;
let connectGeneration = 0;
let recentLogs = [];
let serverMessages = [];
let initPromise = null;
let dnrRuleCounter = 1000;
const activeGeminiStreams = new Map();

function allocateDnrRuleId() {
  dnrRuleCounter = dnrRuleCounter >= 29000 ? 1000 : dnrRuleCounter + 1;
  return dnrRuleCounter;
}

function getTabPreferenceScore(tab, preferredUrl) {
  let score = 0;
  if (tab.active) score += 10;
  if (tab.status === "complete") score += 5;
  if (!preferredUrl || !tab.url) {
    return score;
  }
  try {
    const pref = new URL(preferredUrl);
    const tabUrl = new URL(tab.url);
    const prefPath = pref.pathname.replace(/\/+$/, "");
    const tabPath = tabUrl.pathname.replace(/\/+$/, "");
    if (prefPath && tabPath === prefPath) {
      score += 100;
    } else {
      const contestMatch = prefPath.match(/^(\/group\/[A-Za-z0-9]+\/contest\/\d+|\/(?:contest|gym)\/\d+)/);
      if (contestMatch && tabPath.startsWith(contestMatch[1])) {
        score += 60;
      } else {
        const groupMatch = prefPath.match(/^(\/group\/[A-Za-z0-9]+)/);
        if (groupMatch && tabPath.startsWith(groupMatch[1])) {
          score += 30;
        }
      }
    }
  } catch {
    // Ignore malformed URLs during tab scoring
  }
  return score;
}

async function withTemporaryRefererRule(targetUrl, customReferer, fn) {
  if (
    !customReferer ||
    typeof chrome === "undefined" ||
    !chrome.declarativeNetRequest ||
    typeof chrome.declarativeNetRequest.updateSessionRules !== "function"
  ) {
    return await fn();
  }
  const ruleId = allocateDnrRuleId();
  let filterPrefix = String(targetUrl || "").split("#")[0].split("?")[0];
  try {
    const parsedTarget = new URL(targetUrl);
    filterPrefix = `${parsedTarget.origin}${parsedTarget.pathname}`;
  } catch {
    // Keep stripped fallback prefix
  }
  let ruleInstalled = false;
  try {
    await chrome.declarativeNetRequest.updateSessionRules({
      removeRuleIds: [ruleId],
      addRules: [
        {
          id: ruleId,
          priority: 1,
          action: {
            type: "modifyHeaders",
            requestHeaders: [
              { header: "Referer", operation: "set", value: customReferer },
            ],
          },
          condition: {
            urlFilter: `|${filterPrefix}*`,
            resourceTypes: ["xmlhttprequest", "other"],
          },
        },
      ],
    });
    ruleInstalled = true;
  } catch {
    ruleInstalled = false;
  }
  try {
    return await fn();
  } finally {
    if (ruleInstalled) {
      await chrome.declarativeNetRequest
        .updateSessionRules({ removeRuleIds: [ruleId] })
        .catch(() => {});
    }
  }
}

function updateBadge() {
  if (connectionState === "connected") {
    chrome.action.setBadgeText({ text: "ON" });
    chrome.action.setBadgeBackgroundColor({ color: "#16a34a" });
  } else if (connectionState === "connecting") {
    chrome.action.setBadgeText({ text: "..." });
    chrome.action.setBadgeBackgroundColor({ color: "#d97706" });
  } else {
    chrome.action.setBadgeText({ text: "OFF" });
    chrome.action.setBadgeBackgroundColor({ color: "#64748b" });
  }
}

async function getCodeforcesTabs() {
  try {
    return await chrome.tabs.query({
      url: ["https://codeforces.com/*", "https://*.codeforces.com/*"],
    });
  } catch {
    return [];
  }
}

async function getGeminiTabs() {
  try {
    return await chrome.tabs.query({
      url: ["https://gemini.google.com/*"],
    });
  } catch {
    return [];
  }
}

async function ensureGeminiContentScript(tabId) {
  try {
    const ping = await chrome.tabs.sendMessage(tabId, { type: "GEMINI_PING" });
    if (ping && ping.ok) {
      return ping;
    }
  } catch {
    // Content script not yet injected.
  }

  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["gemini_content.js"],
  });

  return await chrome.tabs.sendMessage(tabId, { type: "GEMINI_PING" });
}

async function waitForTabComplete(tabId, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab && tab.status === "complete") {
        return tab;
      }
    } catch {
      throw new Error("Gemini tab was closed while loading.");
    }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error("Timed out waiting for Gemini tab to finish loading.");
}

async function waitForGeminiReady(tabId, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const ping = await ensureGeminiContentScript(tabId);
      if (ping && ping.ok && ping.hasInput) {
        return ping;
      }
    } catch {
      // Tab may still be initializing
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  return await ensureGeminiContentScript(tabId);
}

async function openOrFindGeminiTab(openIfMissing = true) {
  const existing = await findGeminiTab();
  if (existing) {
    return existing;
  }
  if (!openIfMissing) {
    return null;
  }
  const created = await chrome.tabs.create({
    url: "https://gemini.google.com/app",
    active: true,
  });
  chrome.tabs.update(created.id, { autoDiscardable: false }).catch(() => {});
  await waitForTabComplete(created.id, 25000);
  await waitForGeminiReady(created.id, 20000);
  broadcastStatusToPopup();
  return await chrome.tabs.get(created.id);
}

async function findGeminiTab() {
  const tabs = await getGeminiTabs();
  if (tabs.length === 0) {
    return null;
  }
  tabs.sort((a, b) => {
    const scoreA = (a.active ? 10 : 0) + (a.status === "complete" ? 5 : 0);
    const scoreB = (b.active ? 10 : 0) + (b.status === "complete" ? 5 : 0);
    if (scoreB !== scoreA) return scoreB - scoreA;
    return (b.lastAccessed || 0) - (a.lastAccessed || 0);
  });

  for (const tab of tabs) {
    try {
      if (tab.discarded) {
        await chrome.tabs.reload(tab.id);
        await waitForTabComplete(tab.id, 25000);
        await waitForGeminiReady(tab.id, 20000);
      } else {
        await ensureGeminiContentScript(tab.id);
      }
      chrome.tabs.update(tab.id, { autoDiscardable: false }).catch(() => {});
      return tab;
    } catch {
      // Try next tab
    }
  }
  return null;
}

async function buildStatusPayload() {
  const [cfTabs, geminiTabs] = await Promise.all([
    getCodeforcesTabs(),
    getGeminiTabs(),
  ]);
  return {
    connectionState,
    wsUrl,
    autoConnect,
    lastError,
    connectedAt,
    recentLogs,
    serverMessages,
    codeforcesTabsCount: cfTabs.length,
    geminiTabsCount: geminiTabs.length,
  };
}

function broadcastStatusToPopup() {
  buildStatusPayload()
    .then((status) => {
      chrome.runtime.sendMessage({ type: "STATUS_UPDATE", status }).catch(() => {
        // Popup may be closed; ignore cleanly.
      });
    })
    .catch(() => {});
}

async function appendLog(entry) {
  recentLogs = [entry, ...recentLogs].slice(0, MAX_LOGS);
  try {
    await chrome.storage.local.set({ recentLogs });
  } catch {
    // Ignore storage quota errors
  }
  broadcastStatusToPopup();
}

async function appendServerMessage(msgObj) {
  if (!msgObj || !msgObj.text) return;
  const exists = serverMessages.some((m) => m.id && msgObj.id && m.id === msgObj.id);
  if (exists) return;
  serverMessages = [msgObj, ...serverMessages].slice(0, MAX_SERVER_MESSAGES);
  try {
    await chrome.storage.local.set({ serverMessages });
  } catch {
    // Ignore storage quota errors
  }
  broadcastStatusToPopup();
}

function getHttpApiBaseUrl() {
  const probeUrl = CFBridgeUtils.wsUrlToProbeUrl(wsUrl);
  if (!probeUrl) return null;
  try {
    return new URL(probeUrl).origin;
  } catch {
    return null;
  }
}

async function fetchServerMessagesFromHttp() {
  const baseUrl = getHttpApiBaseUrl();
  if (!baseUrl) {
    throw new Error("Invalid WebSocket URL");
  }
  const resp = await fetch(`${baseUrl}/api/messages`, { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  const data = await resp.json();
  if (Array.isArray(data.messages)) {
    serverMessages = [...data.messages].reverse().slice(0, MAX_SERVER_MESSAGES);
    await chrome.storage.local.set({ serverMessages }).catch(() => {});
    broadcastStatusToPopup();
  }
  return serverMessages;
}

async function handleGeminiReadMessages() {
  const tab = await findGeminiTab();
  if (!tab) {
    return {
      ok: false,
      error: "No open Gemini tab found at https://gemini.google.com/. Please open Gemini in Chrome.",
      messages: [],
    };
  }
  return await chrome.tabs.sendMessage(tab.id, { type: "GEMINI_READ_MESSAGES" });
}

async function startGeminiChatStream({
  streamId,
  prompt,
  new_chat,
  open_if_missing = true,
  timeout_ms,
  source,
}) {
  const startedAt = Date.now();
  let tab = null;
  let openErr = null;
  try {
    tab = await openOrFindGeminiTab(Boolean(open_if_missing));
  } catch (err) {
    openErr = err && err.message ? err.message : String(err);
  }
  if (!tab) {
    const errMsg =
      openErr ||
      "No open Gemini tab found at https://gemini.google.com/. Please open Gemini in Chrome.";
    if (source === "ws") {
      sendWsJson({ type: "gemini_error", id: streamId, error: errMsg });
    }
    await appendLog({
      ts: startedAt,
      method: "GEMINI",
      endpoint: prompt.slice(0, 60),
      status: 0,
      ok: false,
      durationMs: Date.now() - startedAt,
      executedIn: "gemini_web",
      error: errMsg,
    });
    return { ok: false, error: errMsg };
  }

  activeGeminiStreams.set(streamId, {
    startedAt,
    prompt,
    source,
  });

  try {
    await chrome.tabs.sendMessage(tab.id, {
      type: "GEMINI_SEND_AND_STREAM",
      streamId,
      prompt,
      new_chat: Boolean(new_chat),
      timeout_ms: timeout_ms || 120000,
    });
    return { ok: true, streamId };
  } catch (err) {
    activeGeminiStreams.delete(streamId);
    const errMsg = err && err.message ? err.message : String(err);
    if (source === "ws") {
      sendWsJson({ type: "gemini_error", id: streamId, error: errMsg });
    }
    return { ok: false, error: errMsg };
  }
}

function clearTimers() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (heartbeatTimer) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

function closeWebSocket(intentional = false) {
  connectGeneration += 1;
  clearTimers();
  if (ws) {
    const socketToClose = ws;
    ws = null;
    socketToClose.onopen = null;
    socketToClose.onmessage = null;
    socketToClose.onerror = null;
    socketToClose.onclose = null;
    try {
      socketToClose.close(1000, intentional ? "Disconnected by user" : "Reset");
    } catch {
      // Ignore close errors
    }
  }
  connectionState = "disconnected";
  connectedAt = null;
  updateBadge();
  broadcastStatusToPopup();
}

function scheduleReconnect() {
  if (!autoConnect) {
    return;
  }
  if (reconnectTimer) {
    return;
  }
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWebSocket(false);
  }, RECONNECT_INTERVAL_MS);
}

async function isServerReachable(targetWsUrl) {
  const probeUrl = CFBridgeUtils.wsUrlToProbeUrl(targetWsUrl);
  if (!probeUrl) {
    return false;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
  try {
    const resp = await fetch(probeUrl, {
      method: "GET",
      cache: "no-store",
      signal: controller.signal,
    });
    return resp.status < 500;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function sendWsJson(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
    return true;
  }
  return false;
}

async function ensureTabContentScript(tabId) {
  try {
    const ping = await chrome.tabs.sendMessage(tabId, { type: "PING" });
    if (ping && ping.ok) {
      return ping;
    }
  } catch {
    // Content script not yet injected (e.g. tab opened before extension load).
  }

  await chrome.scripting.executeScript({
    target: { tabId },
    files: ["request_utils.js", "content.js"],
  });

  return await chrome.tabs.sendMessage(tabId, { type: "PING" });
}

async function findSameOriginTab(targetOrigin, preferredUrl = null) {
  const tabs = await getCodeforcesTabs();
  const sameOriginTabs = tabs.filter((tab) => {
    if (!tab.url) return false;
    try {
      return new URL(tab.url).origin === targetOrigin;
    } catch {
      return false;
    }
  });

  if (sameOriginTabs.length === 0) {
    return null;
  }

  sameOriginTabs.sort((a, b) => {
    const scoreDiff =
      getTabPreferenceScore(b, preferredUrl) -
      getTabPreferenceScore(a, preferredUrl);
    if (scoreDiff !== 0) {
      return scoreDiff;
    }
    return (b.lastAccessed || 0) - (a.lastAccessed || 0);
  });

  for (const tab of sameOriginTabs) {
    try {
      await ensureTabContentScript(tab.id);
      return tab;
    } catch {
      // Try next tab if this tab rejects scripting (e.g., error page)
    }
  }
  return null;
}

async function fetchCsrfFromBackground(baseOrigin) {
  try {
    const resp = await fetch(`${baseOrigin}/`, {
      method: "GET",
      credentials: "include",
    });
    const html = await resp.text();
    return {
      csrf_token: CFBridgeUtils.extractCsrfFromHtml(html),
      handle: CFBridgeUtils.extractHandleFromHtml(html),
    };
  } catch {
    return { csrf_token: null, handle: null };
  }
}

async function handleGetPageInfo(msg) {
  const targetOrigin = msg.origin && CFBridgeUtils.isAllowedCodeforcesUrl(msg.origin)
    ? new URL(msg.origin).origin
    : CFBridgeUtils.DEFAULT_BASE_URL;

  const tab = await findSameOriginTab(targetOrigin);
  if (tab) {
    try {
      const info = await chrome.tabs.sendMessage(tab.id, {
        type: "GET_PAGE_INFO",
      });
      if (info && info.ok) {
        return {
          ok: true,
          source: "content_script",
          origin: info.origin,
          url: info.url,
          csrf_token: info.csrf_token,
          handle: info.handle,
          error: null,
        };
      }
    } catch {
      // Fall through to background fetch
    }
  }

  const bgInfo = await fetchCsrfFromBackground(targetOrigin);
  return {
    ok: Boolean(bgInfo.csrf_token || bgInfo.handle),
    source: "background",
    origin: targetOrigin,
    url: targetOrigin,
    csrf_token: bgInfo.csrf_token,
    handle: bgInfo.handle,
    error: bgInfo.csrf_token ? null : "Could not retrieve CSRF token from Codeforces.",
  };
}

async function handleBridgeRequest(msg) {
  const startedAt = Date.now();
  const command = {
    endpoint: msg.endpoint,
    method: msg.method || "GET",
    data: msg.data !== undefined ? msg.data : null,
    params: msg.params !== undefined ? msg.params : null,
    headers: msg.headers || {},
    data_type: msg.data_type || "auto",
    include_csrf: Boolean(msg.include_csrf),
    response_type: msg.response_type || "auto",
    timeout_ms: msg.timeout_ms || 30000,
    context: msg.context || "auto",
    require_tab: Boolean(msg.require_tab),
  };

  let targetUrl;
  try {
    targetUrl = CFBridgeUtils.appendQueryParams(
      CFBridgeUtils.resolveEndpointUrl(command.endpoint),
      command.params
    );
  } catch (err) {
    const errResult = {
      ok: false,
      status: 0,
      status_text: "",
      url: String(command.endpoint || ""),
      redirected: false,
      headers: {},
      body: "",
      body_encoding: "utf-8",
      json: null,
      executed_in: "validation",
      error: err && err.message ? err.message : String(err),
    };
    await appendLog({
      ts: startedAt,
      method: command.method,
      endpoint: String(command.endpoint || ""),
      status: 0,
      ok: false,
      durationMs: Date.now() - startedAt,
      executedIn: "validation",
      error: errResult.error,
    });
    return errResult;
  }

  const targetOrigin = new URL(targetUrl).origin;
  const customReferer = CFBridgeUtils.extractCustomReferer(command.headers);
  const preferredUrl = customReferer || targetUrl;

  const result = await withTemporaryRefererRule(targetUrl, customReferer, async () => {
    let innerResult = null;

    if (command.context !== "background") {
      const tab = await findSameOriginTab(targetOrigin, preferredUrl);
      if (tab) {
        try {
          innerResult = await chrome.tabs.sendMessage(tab.id, {
            type: "EXECUTE_REQUEST",
            command,
          });
        } catch {
          innerResult = null;
        }
      } else if (command.require_tab) {
        innerResult = {
          ok: false,
          status: 0,
          status_text: "",
          url: targetUrl,
          redirected: false,
          headers: {},
          body: "",
          body_encoding: "utf-8",
          json: null,
          executed_in: "none",
          error: `No open Codeforces tab found for ${targetOrigin} and require_tab=true.`,
        };
      }
    }

    if (!innerResult) {
      const needsCsrf =
        command.include_csrf ||
        (command.data &&
          typeof command.data === "object" &&
          command.data.csrf_token === "__AUTO__");

      let csrfToken = null;
      if (needsCsrf) {
        const info = await fetchCsrfFromBackground(targetOrigin);
        csrfToken = info.csrf_token;
      }

      innerResult = await CFBridgeUtils.executeFetch(command, {
        baseOrigin: targetOrigin,
        csrfToken,
        executedIn: "background",
      });
    }

    return innerResult;
  });

  await appendLog({
    ts: startedAt,
    method: String(command.method).toUpperCase(),
    endpoint: String(command.endpoint || ""),
    status: result.status,
    ok: Boolean(result.ok),
    durationMs: Date.now() - startedAt,
    executedIn: result.executed_in,
    error: result.error,
  });

  return result;
}

async function connectWebSocket(force = false) {
  if (!force && (connectionState === "connected" || connectionState === "connecting")) {
    return;
  }

  closeWebSocket(false);
  const myGen = connectGeneration;

  if (!wsUrl || (!wsUrl.startsWith("ws://") && !wsUrl.startsWith("wss://"))) {
    lastError = "WebSocket URL must start with ws:// or wss://";
    connectionState = "disconnected";
    updateBadge();
    broadcastStatusToPopup();
    return;
  }

  connectionState = "connecting";
  lastError = null;
  updateBadge();
  broadcastStatusToPopup();

  // Probe the HTTP server silently before creating a WebSocket so Chrome does not
  // emit net::ERR_CONNECTION_REFUSED errors in chrome://extensions while Python is stopped.
  const reachable = await isServerReachable(wsUrl);
  if (myGen !== connectGeneration) {
    return;
  }
  if (!reachable) {
    connectionState = "disconnected";
    lastError = null;
    updateBadge();
    broadcastStatusToPopup();
    scheduleReconnect();
    return;
  }

  let socket;
  try {
    socket = new WebSocket(wsUrl);
  } catch (err) {
    connectionState = "disconnected";
    lastError = err && err.message ? err.message : String(err);
    updateBadge();
    broadcastStatusToPopup();
    scheduleReconnect();
    return;
  }

  ws = socket;

  socket.onopen = () => {
    if (ws !== socket) return;
    connectionState = "connected";
    connectedAt = Date.now();
    lastError = null;
    updateBadge();
    broadcastStatusToPopup();

    sendWsJson({
      type: "hello",
      client: "codeforces-gemini-python-bridge",
      version: "1.2.0",
    });

    heartbeatTimer = setInterval(() => {
      if (ws === socket && socket.readyState === WebSocket.OPEN) {
        sendWsJson({ type: "ping", ts: Date.now() });
      }
    }, HEARTBEAT_INTERVAL_MS);
  };

  socket.onmessage = (event) => {
    if (ws !== socket) return;
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!msg || typeof msg !== "object") {
      return;
    }

    if (msg.type === "ping") {
      sendWsJson({ type: "pong", ts: Date.now() });
      return;
    }
    if (msg.type === "pong" || msg.type === "hello_ack") {
      return;
    }

    if (msg.type === "request") {
      handleBridgeRequest(msg).then((result) => {
        sendWsJson({
          type: "response",
          id: msg.id,
          ...result,
        });
      });
      return;
    }

    if (msg.type === "get_page_info" || msg.type === "get_csrf") {
      handleGetPageInfo(msg).then((info) => {
        sendWsJson({
          type: "response",
          id: msg.id,
          ...info,
        });
      });
      return;
    }

    if (msg.type === "gemini_read_messages") {
      handleGeminiReadMessages().then((res) => {
        sendWsJson({
          type: "response",
          id: msg.id,
          ...res,
        });
      });
      return;
    }

    if (msg.type === "gemini_chat") {
      startGeminiChatStream({
        streamId: msg.id,
        prompt: String(msg.prompt || ""),
        new_chat: msg.new_chat !== undefined ? Boolean(msg.new_chat) : true,
        open_if_missing:
          msg.open_if_missing !== undefined ? Boolean(msg.open_if_missing) : true,
        timeout_ms: msg.timeout_ms || 180000,
        source: "ws",
      });
      return;
    }

    if (msg.type === "server_message" && msg.message) {
      appendServerMessage(msg.message);
      return;
    }

    if (msg.type === "server_messages_list" && Array.isArray(msg.messages)) {
      serverMessages = [...msg.messages].reverse().slice(0, MAX_SERVER_MESSAGES);
      chrome.storage.local.set({ serverMessages }).catch(() => {});
      broadcastStatusToPopup();
    }
  };

  socket.onerror = () => {
    if (ws !== socket) return;
  };

  socket.onclose = () => {
    if (ws !== socket) return;
    clearTimers();
    ws = null;
    connectionState = "disconnected";
    connectedAt = null;
    lastError = null;
    updateBadge();
    broadcastStatusToPopup();
    scheduleReconnect();
  };
}

async function ensureInitialized() {
  if (!initPromise) {
    initPromise = (async () => {
      try {
        const stored = await chrome.storage.local.get([
          "wsUrl",
          "autoConnect",
          "recentLogs",
          "serverMessages",
        ]);
        if (typeof stored.wsUrl === "string" && stored.wsUrl.trim()) {
          wsUrl = stored.wsUrl.trim();
        }
        if (typeof stored.autoConnect === "boolean") {
          autoConnect = stored.autoConnect;
        }
        if (Array.isArray(stored.recentLogs)) {
          recentLogs = stored.recentLogs.slice(0, MAX_LOGS);
        }
        if (Array.isArray(stored.serverMessages)) {
          serverMessages = stored.serverMessages.slice(0, MAX_SERVER_MESSAGES);
        }
      } catch {
        // Ignore storage read errors
      }

      try {
        await chrome.alarms.create(KEEPALIVE_ALARM_NAME, {
          periodInMinutes: 0.5,
        });
      } catch {
        // Ignore alarm errors
      }

      updateBadge();
      if (autoConnect) {
        connectWebSocket(false);
      }
    })();
  }
  return initPromise;
}

chrome.runtime.onInstalled.addListener(() => {
  ensureInitialized();
});

chrome.runtime.onStartup.addListener(() => {
  ensureInitialized();
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === KEEPALIVE_ALARM_NAME) {
    await ensureInitialized();
    if (autoConnect && connectionState === "disconnected") {
      connectWebSocket(false);
    }
  }
});

chrome.runtime.onConnect.addListener((port) => {
  if (port.name === "gemini-keepalive") {
    ensureInitialized();
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message !== "object") {
    return false;
  }

  (async () => {
    await ensureInitialized();

    if (message.type === "GEMINI_STREAM_CHUNK") {
      const meta = activeGeminiStreams.get(message.streamId);
      const isWsStream = meta ? meta.source === "ws" : !String(message.streamId || "").startsWith("popup-");
      if (isWsStream) {
        sendWsJson({
          type: "gemini_chunk",
          id: message.streamId,
          delta: message.delta || "",
          text: message.text || "",
        });
      }
      chrome.runtime
        .sendMessage({
          type: "GEMINI_POPUP_STREAM",
          event: "chunk",
          streamId: message.streamId,
          delta: message.delta || "",
          text: message.text || "",
        })
        .catch(() => {});
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "GEMINI_STREAM_DONE") {
      const meta = activeGeminiStreams.get(message.streamId);
      activeGeminiStreams.delete(message.streamId);
      const isWsStream = meta ? meta.source === "ws" : !String(message.streamId || "").startsWith("popup-");
      if (isWsStream) {
        sendWsJson({
          type: "gemini_done",
          id: message.streamId,
          delta: message.delta || "",
          text: message.text || "",
        });
      }
      if (meta) {
        await appendLog({
          ts: meta.startedAt,
          method: "GEMINI",
          endpoint: meta.prompt.slice(0, 60),
          status: 200,
          ok: true,
          durationMs: Date.now() - meta.startedAt,
          executedIn: "gemini_web",
          error: null,
        });
      }
      chrome.runtime
        .sendMessage({
          type: "GEMINI_POPUP_STREAM",
          event: "done",
          streamId: message.streamId,
          delta: message.delta || "",
          text: message.text || "",
        })
        .catch(() => {});
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "GEMINI_STREAM_ERROR") {
      const meta = activeGeminiStreams.get(message.streamId);
      activeGeminiStreams.delete(message.streamId);
      const isWsStream = meta ? meta.source === "ws" : !String(message.streamId || "").startsWith("popup-");
      if (isWsStream) {
        sendWsJson({
          type: "gemini_error",
          id: message.streamId,
          error: message.error || "Gemini stream error",
        });
      }
      if (meta) {
        await appendLog({
          ts: meta.startedAt,
          method: "GEMINI",
          endpoint: meta.prompt.slice(0, 60),
          status: 0,
          ok: false,
          durationMs: Date.now() - meta.startedAt,
          executedIn: "gemini_web",
          error: message.error || "Gemini stream error",
        });
      }
      chrome.runtime
        .sendMessage({
          type: "GEMINI_POPUP_STREAM",
          event: "error",
          streamId: message.streamId,
          error: message.error || "Gemini stream error",
        })
        .catch(() => {});
      sendResponse({ ok: true });
      return;
    }

    if (message.type === "GET_STATUS") {
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "SET_CONFIG") {
      if (typeof message.wsUrl === "string" && message.wsUrl.trim()) {
        wsUrl = message.wsUrl.trim();
      }
      if (typeof message.autoConnect === "boolean") {
        autoConnect = message.autoConnect;
      }
      await chrome.storage.local.set({ wsUrl, autoConnect });
      if (autoConnect) {
        connectWebSocket(true);
      } else {
        closeWebSocket(true);
      }
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "RECONNECT") {
      connectWebSocket(true);
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "DISCONNECT") {
      autoConnect = false;
      await chrome.storage.local.set({ autoConnect: false });
      closeWebSocket(true);
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "CLEAR_LOGS") {
      recentLogs = [];
      await chrome.storage.local.set({ recentLogs: [] });
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "TEST_REQUEST") {
      const result = await handleBridgeRequest(
        message.command || {
          endpoint: "/api/user.info?handles=tourist",
          method: "GET",
        }
      );
      sendResponse({ result, status: await buildStatusPayload() });
      return;
    }

    if (message.type === "READ_SERVER_MESSAGES") {
      try {
        const messages = await fetchServerMessagesFromHttp();
        sendResponse({ ok: true, messages, status: await buildStatusPayload() });
      } catch (err) {
        if (connectionState === "connected") {
          sendWsJson({ type: "get_server_messages", id: String(Date.now()) });
        }
        sendResponse({
          ok: false,
          error: err && err.message ? err.message : String(err),
          messages: serverMessages,
          status: await buildStatusPayload(),
        });
      }
      return;
    }

    if (message.type === "CLEAR_SERVER_MESSAGES") {
      serverMessages = [];
      await chrome.storage.local.set({ serverMessages: [] });
      sendResponse(await buildStatusPayload());
      return;
    }

    if (message.type === "GEMINI_POPUP_CHAT") {
      const streamId = `popup-${Date.now()}`;
      const res = await startGeminiChatStream({
        streamId,
        prompt: String(message.prompt || ""),
        new_chat: Boolean(message.new_chat),
        timeout_ms: 120000,
        source: "popup",
      });
      sendResponse(res);
      return;
    }

    if (message.type === "GEMINI_POPUP_READ") {
      const res = await handleGeminiReadMessages();
      sendResponse(res);
      return;
    }
  })().catch((err) => {
    sendResponse({
      error: err && err.message ? err.message : String(err),
    });
  });

  return true;
});

ensureInitialized();
