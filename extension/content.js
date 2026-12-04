(function () {
  "use strict";

  if (globalThis.__cfBridgeContentLoaded) {
    return;
  }
  globalThis.__cfBridgeContentLoaded = true;

  const utils = globalThis.CFBridgeUtils;

  function getDomCsrfToken() {
    const meta = document.querySelector('meta[name="X-Csrf-Token"]');
    if (meta && meta.content) {
      return meta.content.trim();
    }
    const input = document.querySelector('input[name="csrf_token"]');
    if (input && input.value) {
      return input.value.trim();
    }
    return null;
  }

  function getDomHandle() {
    const profileLink = document.querySelector(
      '.lang-chooser a[href^="/profile/"], .header a[href^="/profile/"]'
    );
    if (profileLink) {
      const href = profileLink.getAttribute("href") || "";
      const match = href.match(/^\/profile\/([^/?#]+)/);
      if (match && match[1]) {
        return decodeURIComponent(match[1]);
      }
    }
    return utils.extractHandleFromHtml(document.documentElement?.innerHTML || "");
  }

  async function resolveCsrfToken() {
    const domToken = getDomCsrfToken();
    if (domToken) {
      return domToken;
    }
    try {
      const resp = await fetch(`${location.origin}/`, {
        method: "GET",
        credentials: "include",
      });
      const html = await resp.text();
      return utils.extractCsrfFromHtml(html);
    } catch {
      return null;
    }
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") {
      return false;
    }

    if (message.type === "PING" || message.type === "GET_PAGE_INFO") {
      sendResponse({
        ok: true,
        origin: location.origin,
        url: location.href,
        csrf_token: getDomCsrfToken(),
        handle: getDomHandle(),
      });
      return false;
    }

    if (message.type === "EXECUTE_REQUEST") {
      (async () => {
        const command = message.command || {};
        const needsCsrf =
          Boolean(command.include_csrf) ||
          (command.data &&
            typeof command.data === "object" &&
            command.data.csrf_token === "__AUTO__");

        const csrfToken = needsCsrf ? await resolveCsrfToken() : null;
        const result = await utils.executeFetch(command, {
          baseOrigin: location.origin,
          csrfToken,
          executedIn: "content_script",
        });
        sendResponse(result);
      })().catch((err) => {
        sendResponse({
          ok: false,
          status: 0,
          status_text: "",
          url: String(message?.command?.endpoint || ""),
          redirected: false,
          headers: {},
          body: "",
          body_encoding: "utf-8",
          json: null,
          executed_in: "content_script",
          error: err && err.message ? err.message : String(err),
        });
      });
      return true;
    }

    return false;
  });
})();
