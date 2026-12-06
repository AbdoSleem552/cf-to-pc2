(function () {
  "use strict";

  if (globalThis.__geminiBridgeContentLoaded) {
    return;
  }
  globalThis.__geminiBridgeContentLoaded = true;

  const INPUT_SELECTORS = [
    'rich-textarea div[contenteditable="true"]',
    'div.ql-editor[contenteditable="true"]',
    'div[role="textbox"][contenteditable="true"]',
    '[contenteditable="true"][aria-label*="prompt" i]',
    '[contenteditable="true"][aria-label*="Enter a prompt" i]',
    "rich-textarea textarea",
    "textarea",
  ];

  const SEND_BUTTON_SELECTORS = [
    'button[aria-label*="Send message" i]:not([disabled])',
    'button[aria-label*="Send" i]:not([disabled])',
    "button.send-button:not([disabled])",
    'button[data-testid*="send" i]:not([disabled])',
  ];

  const STOP_BUTTON_SELECTORS = [
    'button[aria-label*="Stop generating" i]',
    'button[aria-label*="Stop response" i]',
    'button[aria-label*="Stop" i]',
    'button[mattooltip*="Stop" i]',
    ".stop-button",
  ];

  const IGNORED_NODE_SELECTOR = [
    "model-thoughts",
    ".model-thoughts",
    ".thinking-container",
    ".thought-process",
    '[data-test-id*="thought" i]',
    "message-actions",
    ".response-footer",
    ".code-block-decoration",
    "button",
    "mat-icon",
    "mat-progress-bar",
    "mat-spinner",
    "script",
    "style",
  ].join(", ");

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function findPromptInput() {
    for (const sel of INPUT_SELECTORS) {
      const candidates = document.querySelectorAll(sel);
      for (const el of candidates) {
        if (isVisible(el)) {
          return el;
        }
      }
    }
    return null;
  }

  function findSendButton() {
    for (const sel of SEND_BUTTON_SELECTORS) {
      const candidates = document.querySelectorAll(sel);
      for (const el of candidates) {
        if (isVisible(el) && el.getAttribute("aria-disabled") !== "true") {
          return el;
        }
      }
    }
    const icons = document.querySelectorAll('mat-icon[fonticon="send"], mat-icon');
    for (const icon of icons) {
      if (
        (icon.textContent || "").trim() === "send" ||
        icon.getAttribute("fonticon") === "send"
      ) {
        const btn = icon.closest("button");
        if (
          btn &&
          !btn.disabled &&
          btn.getAttribute("aria-disabled") !== "true" &&
          isVisible(btn)
        ) {
          return btn;
        }
      }
    }
    return null;
  }

  function isGenerating(targetNode) {
    for (const sel of STOP_BUTTON_SELECTORS) {
      const candidates = document.querySelectorAll(sel);
      for (const el of candidates) {
        if (isVisible(el)) {
          return true;
        }
      }
    }

    const icons = document.querySelectorAll("button mat-icon");
    for (const icon of icons) {
      const name = (
        icon.getAttribute("fonticon") ||
        icon.textContent ||
        ""
      )
        .trim()
        .toLowerCase();
      if (name === "stop" || name === "stop_circle") {
        const btn = icon.closest("button");
        if (btn && isVisible(btn)) {
          return true;
        }
      }
    }

    if (targetNode) {
      if (
        targetNode.querySelector(
          '[aria-busy="true"], mat-progress-bar, mat-spinner, .streaming, .generating'
        )
      ) {
        return true;
      }
    }

    return false;
  }

  function hasResponseFooter(targetNode) {
    if (!targetNode) return false;
    const footerSelectors = [
      "message-actions",
      ".response-footer",
      'button[aria-label*="Good response" i]',
      'button[aria-label*="Bad response" i]',
      'button[aria-label*="Thumbs up" i]',
      'button[aria-label*="Regenerate" i]',
      'button[aria-label*="More options" i]',
    ];
    for (const sel of footerSelectors) {
      const el = targetNode.querySelector(sel);
      if (el && isVisible(el)) {
        return true;
      }
    }
    const copyBtns = targetNode.querySelectorAll('button[aria-label*="Copy" i]');
    for (const btn of copyBtns) {
      if (!btn.closest("code-block, pre") && isVisible(btn)) {
        return true;
      }
    }
    return false;
  }

  function getModelResponseElements() {
    const primary = Array.from(document.querySelectorAll("model-response"));
    if (primary.length > 0) return primary;

    return Array.from(
      document.querySelectorAll(
        '.model-response-container, [data-message-author-role="model"]'
      )
    );
  }

  function extractCodeBlockMarkdown(blockEl) {
    const codeEl = blockEl.querySelector("pre code") || blockEl.querySelector("pre");
    if (!codeEl) {
      return "";
    }
    const rawCode = (codeEl.textContent || "").replace(/\u00a0/g, " ");
    let lang = "";
    const langClass = Array.from(codeEl.classList || []).find((c) =>
      c.startsWith("language-")
    );
    if (langClass) {
      lang = langClass.slice("language-".length).trim();
    } else {
      const dec = blockEl.querySelector(
        ".code-block-decoration span, .code-block-header span"
      );
      const candidate = (dec && dec.textContent ? dec.textContent : "").trim();
      if (
        candidate &&
        candidate.length <= 24 &&
        !/copy|code|caution/i.test(candidate)
      ) {
        lang = candidate.toLowerCase();
      }
    }
    const trimmedCode = rawCode.replace(/^\n+|\n+$/g, "");
    return `\n\`\`\`${lang}\n${trimmedCode}\n\`\`\`\n`;
  }

  function serializeContentNode(root) {
    const parts = [];
    const BLOCK_TAGS = new Set([
      "p",
      "div",
      "li",
      "h1",
      "h2",
      "h3",
      "h4",
      "h5",
      "h6",
      "blockquote",
      "tr",
      "section",
    ]);

    function walk(node) {
      if (!node) return;
      if (node.nodeType === Node.TEXT_NODE) {
        parts.push((node.nodeValue || "").replace(/\u00a0/g, " "));
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) {
        return;
      }
      const el = node;
      const tag = el.tagName.toLowerCase();

      if (el.matches(IGNORED_NODE_SELECTOR)) {
        return;
      }

      if (tag === "code-block" || (tag === "pre" && !el.closest("code-block"))) {
        const md = extractCodeBlockMarkdown(el);
        if (md) {
          parts.push(md);
          return;
        }
      }

      if (tag === "code" && !el.closest("pre, code-block")) {
        parts.push(`\`${(el.textContent || "").replace(/\u00a0/g, " ")}\``);
        return;
      }

      if (tag === "br") {
        parts.push("\n");
        return;
      }

      const isBlock = BLOCK_TAGS.has(tag);
      if (isBlock && parts.length > 0 && !parts[parts.length - 1].endsWith("\n")) {
        parts.push("\n");
      }
      if (tag === "li") {
        parts.push("- ");
      }

      for (const child of el.childNodes) {
        walk(child);
      }

      if (isBlock && parts.length > 0 && !parts[parts.length - 1].endsWith("\n")) {
        parts.push("\n");
      }
    }

    walk(root);
    return parts
      .join("")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function extractTextFromUserNode(node) {
    const specific =
      node.querySelector(".query-text") ||
      node.querySelector(".user-query-text") ||
      node.querySelector("p");
    return ((specific || node).innerText || "").trim();
  }

  function extractTextFromModelNode(node) {
    const containers = Array.from(
      node.querySelectorAll("message-content .markdown, message-content")
    ).filter((el) => {
      if (el.closest("model-thoughts, .model-thoughts, .thinking-container")) {
        return false;
      }
      // Avoid double-counting parent message-content when its .markdown child is also matched
      if (el.tagName.toLowerCase() === "message-content" && el.querySelector(".markdown")) {
        return false;
      }
      return true;
    });

    const targets =
      containers.length > 0
        ? containers
        : Array.from(
            node.querySelectorAll(".markdown, .response-content")
          ).filter(
            (el) => !el.closest("model-thoughts, .model-thoughts, .thinking-container")
          );

    if (targets.length > 0) {
      const combined = targets
        .map((el) => serializeContentNode(el))
        .filter(Boolean)
        .join("\n\n")
        .trim();
      if (combined) {
        return combined;
      }
    }

    return serializeContentNode(node) || (node.innerText || "").trim();
  }

  function readConversationMessages() {
    const turnNodes = Array.from(
      document.querySelectorAll(
        'user-query, model-response, [data-message-author-role="user"], [data-message-author-role="model"]'
      )
    );

    const messages = [];
    for (const node of turnNodes) {
      const tag = node.tagName ? node.tagName.toLowerCase() : "";
      const roleAttr = node.getAttribute("data-message-author-role");
      const isUser = tag === "user-query" || roleAttr === "user";
      const text = isUser
        ? extractTextFromUserNode(node)
        : extractTextFromModelNode(node);

      if (text) {
        messages.push({
          role: isUser ? "user" : "model",
          text,
        });
      }
    }
    return messages;
  }

  async function setPromptText(inputEl, prompt) {
    inputEl.focus();

    if (inputEl.tagName.toLowerCase() === "textarea") {
      const nativeSetter = Object.getOwnPropertyDescriptor(
        window.HTMLTextAreaElement.prototype,
        "value"
      )?.set;
      if (nativeSetter) {
        nativeSetter.call(inputEl, prompt);
      } else {
        inputEl.value = prompt;
      }
      inputEl.dispatchEvent(new Event("input", { bubbles: true }));
      inputEl.dispatchEvent(new Event("change", { bubbles: true }));
      return;
    }

    // ContentEditable (Quill / rich-textarea): clear first
    try {
      document.execCommand("selectAll", false, null);
      document.execCommand("delete", false, null);
    } catch {
      inputEl.textContent = "";
    }

    // Prefer synthetic paste so large multi-line prompts are not truncated by execCommand
    try {
      const dt = new DataTransfer();
      dt.setData("text/plain", prompt);
      const pasteEvent = new ClipboardEvent("paste", {
        bubbles: true,
        cancelable: true,
        clipboardData: dt,
      });
      inputEl.dispatchEvent(pasteEvent);
      await sleep(50);
      if ((inputEl.innerText || "").trim().length >= Math.min(prompt.trim().length, 1)) {
        return;
      }
    } catch {
      // Fall through to execCommand / DOM insertion
    }

    try {
      const inserted = document.execCommand("insertText", false, prompt);
      if (inserted && (inputEl.innerText || "").trim().length > 0) {
        inputEl.dispatchEvent(new Event("input", { bubbles: true }));
        return;
      }
    } catch {
      // Fall through
    }

    inputEl.textContent = prompt;
    inputEl.dispatchEvent(
      new InputEvent("input", {
        bubbles: true,
        cancelable: true,
        inputType: "insertText",
        data: prompt,
      })
    );
    inputEl.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function tryStartNewChat() {
    if (
      getModelResponseElements().length === 0 &&
      readConversationMessages().length === 0
    ) {
      return true;
    }

    const selectors = [
      'button[aria-label*="New chat" i]',
      'a[aria-label*="New chat" i]',
      'a[href="/app"]',
      '[data-test-id="new-chat-button"]',
    ];
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && isVisible(el)) {
        el.click();
        const deadline = Date.now() + 5000;
        while (Date.now() < deadline) {
          await sleep(150);
          if (getModelResponseElements().length === 0 && findPromptInput()) {
            return true;
          }
        }
        return true;
      }
    }
    return false;
  }

  async function waitForPromptInput(timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const el = findPromptInput();
      if (el) return el;
      await sleep(150);
    }
    return null;
  }

  async function waitForSendButton(timeoutMs = 5000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const btn = findSendButton();
      if (btn) return btn;
      await sleep(80);
    }
    return null;
  }

  async function sendAndStreamToBackground(streamId, prompt, options = {}) {
    const timeoutMs = Number(options.timeout_ms) || 180000;
    const newChat = Boolean(options.new_chat);

    if (newChat) {
      await tryStartNewChat();
    }

    const inputEl = await waitForPromptInput(15000);
    if (!inputEl) {
      throw new Error(
        "Could not find Gemini prompt input box. Make sure you are logged into gemini.google.com."
      );
    }

    const initialModelCount = getModelResponseElements().length;
    await setPromptText(inputEl, prompt);
    await sleep(120);

    const sendBtn = await waitForSendButton(5000);
    if (sendBtn) {
      sendBtn.click();
    } else {
      inputEl.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
          bubbles: true,
        })
      );
    }

    const startedAt = Date.now();
    let targetNode = null;
    let emittedText = "";
    let lastText = "";
    let lastChangeAt = Date.now();
    let sawGenerating = false;

    const findNewModelNode = () => {
      const nodes = getModelResponseElements();
      if (nodes.length > initialModelCount) {
        return nodes[nodes.length - 1];
      }
      return null;
    };

    const emitWordChunks = (fullText) => {
      if (!fullText.startsWith(emittedText)) {
        // DOM re-rendered/reformatted previous text; avoid emitting duplicate chunks.
        // Final authoritative text will still be reconciled at GEMINI_STREAM_DONE.
        return;
      }
      const pending = fullText.slice(emittedText.length);
      if (!pending) {
        return;
      }

      let cut = -1;
      for (let i = pending.length - 1; i >= 0; i--) {
        if (/\s/.test(pending[i])) {
          cut = i + 1;
          break;
        }
      }

      if (cut === -1 && pending.length >= 48) {
        cut = pending.length;
      }

      if (cut > 0) {
        const delta = pending.slice(0, cut);
        emittedText = fullText.slice(0, emittedText.length + cut);
        chrome.runtime
          .sendMessage({
            type: "GEMINI_STREAM_CHUNK",
            streamId,
            delta,
            text: emittedText,
          })
          .catch(() => {});
      }
    };

    while (Date.now() - startedAt < timeoutMs) {
      await sleep(80);

      if (!targetNode) {
        targetNode = findNewModelNode();
        if (!targetNode) {
          continue;
        }
        lastChangeAt = Date.now();
      }

      const generating = isGenerating(targetNode);
      if (generating) {
        sawGenerating = true;
      }

      const currentText = extractTextFromModelNode(targetNode);
      if (currentText !== lastText) {
        lastText = currentText;
        lastChangeAt = Date.now();
        emitWordChunks(currentText);
      }

      const quietMs = Date.now() - lastChangeAt;
      const footerReady = hasResponseFooter(targetNode);
      const readyToFinish =
        !generating &&
        currentText.length > 0 &&
        ((footerReady && quietMs >= 700) ||
          (sawGenerating && quietMs >= 2000) ||
          quietMs >= 3000);

      if (readyToFinish) {
        // Double-check after a short settle delay so trailing tokens are never clipped
        await sleep(150);
        const finalCheckText = extractTextFromModelNode(targetNode);
        if (finalCheckText !== currentText || isGenerating(targetNode)) {
          lastText = finalCheckText;
          lastChangeAt = Date.now();
          emitWordChunks(finalCheckText);
          continue;
        }

        const remaining = finalCheckText.startsWith(emittedText)
          ? finalCheckText.slice(emittedText.length)
          : "";
        chrome.runtime
          .sendMessage({
            type: "GEMINI_STREAM_DONE",
            streamId,
            delta: remaining,
            text: finalCheckText,
          })
          .catch(() => {});
        return;
      }
    }

    throw new Error(`Timed out after ${timeoutMs} ms waiting for Gemini response.`);
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") {
      return false;
    }

    if (message.type === "GEMINI_PING") {
      sendResponse({
        ok: true,
        url: location.href,
        hasInput: Boolean(findPromptInput()),
        messageCount: readConversationMessages().length,
      });
      return false;
    }

    if (message.type === "GEMINI_READ_MESSAGES") {
      try {
        const messages = readConversationMessages();
        sendResponse({
          ok: true,
          url: location.href,
          messages,
        });
      } catch (err) {
        sendResponse({
          ok: false,
          error: err && err.message ? err.message : String(err),
          messages: [],
        });
      }
      return false;
    }

    if (message.type === "GEMINI_SEND_AND_STREAM") {
      const { streamId, prompt, new_chat, timeout_ms } = message;
      sendResponse({ ok: true, started: true, streamId });

      sendAndStreamToBackground(streamId, prompt, { new_chat, timeout_ms }).catch(
        (err) => {
          chrome.runtime
            .sendMessage({
              type: "GEMINI_STREAM_ERROR",
              streamId,
              error: err && err.message ? err.message : String(err),
            })
            .catch(() => {});
        }
      );
      return false;
    }

    return false;
  });
})();
