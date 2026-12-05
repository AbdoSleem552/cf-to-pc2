(function (root) {
  "use strict";

  const DEFAULT_BASE_URL = "https://codeforces.com";
  const DEFAULT_TIMEOUT_MS = 30000;

  function isPlainObject(value) {
    return (
      value !== null &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      Object.prototype.toString.call(value) === "[object Object]"
    );
  }

  function isAllowedCodeforcesUrl(urlStr) {
    try {
      const parsed = new URL(urlStr);
      if (parsed.protocol !== "https:") {
        return false;
      }
      const host = parsed.hostname.toLowerCase();
      return host === "codeforces.com" || host.endsWith(".codeforces.com");
    } catch {
      return false;
    }
  }

  function resolveEndpointUrl(endpoint, baseOrigin = DEFAULT_BASE_URL) {
    if (typeof endpoint !== "string" || !endpoint.trim()) {
      throw new Error("Request 'endpoint' must be a non-empty string.");
    }

    const trimmed = endpoint.trim();
    const effectiveBase = isAllowedCodeforcesUrl(baseOrigin)
      ? baseOrigin
      : DEFAULT_BASE_URL;

    let resolved;
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) {
      resolved = new URL(trimmed).toString();
    } else {
      const normalizedPath = trimmed.startsWith("/") ? trimmed : "/" + trimmed;
      resolved = new URL(normalizedPath, effectiveBase).toString();
    }

    if (!isAllowedCodeforcesUrl(resolved)) {
      throw new Error(
        `Blocked endpoint outside allowed Codeforces domains: ${resolved}`
      );
    }

    return resolved;
  }

  function appendQueryParams(urlStr, params) {
    if (!isPlainObject(params)) {
      return urlStr;
    }
    const url = new URL(urlStr);
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null) {
        continue;
      }
      if (Array.isArray(value)) {
        for (const item of value) {
          if (item !== undefined && item !== null) {
            url.searchParams.append(key, String(item));
          }
        }
      } else if (isPlainObject(value)) {
        url.searchParams.append(key, JSON.stringify(value));
      } else {
        url.searchParams.append(key, String(value));
      }
    }
    return url.toString();
  }

  function findHeaderKey(headers, targetLower) {
    for (const key of Object.keys(headers)) {
      if (key.toLowerCase() === targetLower) {
        return key;
      }
    }
    return null;
  }

  function getHeaderValue(headers, targetLower) {
    const key = findHeaderKey(headers, targetLower);
    return key ? headers[key] : undefined;
  }

  function setHeaderIfMissing(headers, name, value) {
    if (!findHeaderKey(headers, name.toLowerCase())) {
      headers[name] = value;
    }
  }

  function deleteHeaderCaseInsensitive(headers, targetLower) {
    for (const key of Object.keys(headers)) {
      if (key.toLowerCase() === targetLower) {
        delete headers[key];
      }
    }
  }

  function base64ToUint8Array(base64Str) {
    const binary = atob(base64Str);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      bytes[i] = binary.charCodeAt(i);
    }
    return bytes;
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const chunkSize = 0x8000;
    const chunks = [];
    for (let i = 0; i < bytes.length; i += chunkSize) {
      const sub = bytes.subarray(i, i + chunkSize);
      chunks.push(String.fromCharCode.apply(null, sub));
    }
    return btoa(chunks.join(""));
  }

  function buildFormData(obj) {
    const formData = new FormData();
    for (const [key, value] of Object.entries(obj)) {
      if (value === undefined || value === null) {
        continue;
      }
      if (isPlainObject(value) && value.__file__ === true) {
        const filename = value.filename || "file.txt";
        const mimeType = value.mime_type || "application/octet-stream";
        let blob;
        if (typeof value.content_base64 === "string") {
          blob = new Blob([base64ToUint8Array(value.content_base64)], {
            type: mimeType,
          });
        } else {
          blob = new Blob([String(value.content ?? "")], { type: mimeType });
        }
        formData.append(key, blob, filename);
      } else if (Array.isArray(value)) {
        for (const item of value) {
          if (item !== undefined && item !== null) {
            formData.append(key, String(item));
          }
        }
      } else if (isPlainObject(value)) {
        formData.append(key, JSON.stringify(value));
      } else {
        formData.append(key, String(value));
      }
    }
    return formData;
  }

  function buildUrlSearchParams(obj) {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(obj)) {
      if (value === undefined || value === null) {
        continue;
      }
      if (Array.isArray(value)) {
        for (const item of value) {
          if (item !== undefined && item !== null) {
            search.append(key, String(item));
          }
        }
      } else if (isPlainObject(value)) {
        search.append(key, JSON.stringify(value));
      } else {
        search.append(key, String(value));
      }
    }
    return search.toString();
  }

  function extractCsrfFromHtml(html) {
    if (typeof html !== "string" || !html) {
      return null;
    }
    const metaMatch =
      html.match(
        /<meta\s+name=["']X-Csrf-Token["']\s+content=["']([^"']+)["']/i
      ) ||
      html.match(
        /<meta\s+content=["']([^"']+)["']\s+name=["']X-Csrf-Token["']/i
      );
    if (metaMatch && metaMatch[1]) {
      return metaMatch[1];
    }
    const inputMatch =
      html.match(/name=["']csrf_token["'][^>]*value=["']([^"']+)["']/i) ||
      html.match(/value=["']([^"']+)["'][^>]*name=["']csrf_token["']/i);
    if (inputMatch && inputMatch[1]) {
      return inputMatch[1];
    }
    return null;
  }

  function extractHandleFromHtml(html) {
    if (typeof html !== "string" || !html) {
      return null;
    }
    const handleMatch = html.match(
      /var\s+handle\s*=\s*["']([^"']+)["']/i
    ) || html.match(/href=["']\/profile\/([^"'/?#]+)["'][^>]*>[^<]*<\/a>\s*\|\s*<a[^>]*href=["']\/[^"']*logout/i);
    return handleMatch && handleMatch[1] ? handleMatch[1] : null;
  }

  function determineBodyMode(dataType, contentTypeHeader) {
    const normalizedType = String(dataType || "auto").toLowerCase();
    const ct = String(contentTypeHeader || "").toLowerCase();

    if (normalizedType === "json" || ct.includes("application/json")) {
      return "json";
    }
    if (
      normalizedType === "multipart" ||
      normalizedType === "form-data" ||
      ct.includes("multipart/form-data")
    ) {
      return "multipart";
    }
    if (
      normalizedType === "form" ||
      normalizedType === "urlencoded" ||
      ct.includes("application/x-www-form-urlencoded")
    ) {
      return "form";
    }
    if (normalizedType === "text" || normalizedType === "raw") {
      return "text";
    }
    return "form";
  }

  function extractCustomReferer(headers) {
    if (!isPlainObject(headers)) {
      return null;
    }
    const raw = getHeaderValue(headers, "referer");
    if (typeof raw !== "string") {
      return null;
    }
    const trimmed = raw.trim();
    return isAllowedCodeforcesUrl(trimmed) ? trimmed : null;
  }

  function prepareFetchRequest(command, options = {}) {
    const method = String(command.method || "GET").trim().toUpperCase();
    if (!method) {
      throw new Error("HTTP method must not be empty.");
    }

    let url = resolveEndpointUrl(command.endpoint, options.baseOrigin);
    if (isPlainObject(command.params)) {
      url = appendQueryParams(url, command.params);
    }

    const headers = {};
    if (isPlainObject(command.headers)) {
      for (const [key, value] of Object.entries(command.headers)) {
        if (value !== undefined && value !== null) {
          headers[String(key)] = String(value);
        }
      }
    }
    // Referer is a forbidden Fetch header in JS; it is applied via DNR session rules when provided.
    deleteHeaderCaseInsensitive(headers, "referer");

    const timeoutMs =
      typeof command.timeout_ms === "number" && command.timeout_ms > 0
        ? command.timeout_ms
        : DEFAULT_TIMEOUT_MS;

    const responseType = String(command.response_type || "auto").toLowerCase();
    const hasNoBodyMethod = method === "GET" || method === "HEAD";

    let body;
    let rawData = command.data;

    if (hasNoBodyMethod) {
      if (isPlainObject(rawData)) {
        url = appendQueryParams(url, rawData);
      } else if (typeof rawData === "string" && rawData.length > 0) {
        throw new Error(
          `${method} requests cannot include a raw string body; pass an object for query parameters.`
        );
      }
      if (command.include_csrf && options.csrfToken) {
        url = appendQueryParams(url, { csrf_token: options.csrfToken });
      }
    } else {
      let dataForBody = isPlainObject(rawData) ? { ...rawData } : rawData;

      if (command.include_csrf && options.csrfToken) {
        if (dataForBody === undefined || dataForBody === null) {
          dataForBody = { csrf_token: options.csrfToken };
        } else if (isPlainObject(dataForBody)) {
          if (
            dataForBody.csrf_token === undefined ||
            dataForBody.csrf_token === null ||
            dataForBody.csrf_token === "__AUTO__"
          ) {
            dataForBody.csrf_token = options.csrfToken;
          }
        }
        setHeaderIfMissing(headers, "X-Csrf-Token", options.csrfToken);
      } else if (
        isPlainObject(dataForBody) &&
        dataForBody.csrf_token === "__AUTO__" &&
        options.csrfToken
      ) {
        dataForBody.csrf_token = options.csrfToken;
        setHeaderIfMissing(headers, "X-Csrf-Token", options.csrfToken);
      }

      if (dataForBody !== undefined && dataForBody !== null) {
        const contentType = getHeaderValue(headers, "content-type");
        const mode = determineBodyMode(command.data_type, contentType);

        if (typeof dataForBody === "string") {
          body = dataForBody;
          if (mode === "json") {
            setHeaderIfMissing(
              headers,
              "Content-Type",
              "application/json; charset=UTF-8"
            );
          } else if (mode === "form") {
            setHeaderIfMissing(
              headers,
              "Content-Type",
              "application/x-www-form-urlencoded; charset=UTF-8"
            );
          }
        } else if (isPlainObject(dataForBody)) {
          if (mode === "json") {
            body = JSON.stringify(dataForBody);
            setHeaderIfMissing(
              headers,
              "Content-Type",
              "application/json; charset=UTF-8"
            );
          } else if (mode === "multipart") {
            body = buildFormData(dataForBody);
            // Let fetch generate the multipart boundary automatically.
            deleteHeaderCaseInsensitive(headers, "content-type");
          } else {
            body = buildUrlSearchParams(dataForBody);
            setHeaderIfMissing(
              headers,
              "Content-Type",
              "application/x-www-form-urlencoded; charset=UTF-8"
            );
          }
        } else {
          body = String(dataForBody);
        }
      }
    }

    const fetchOptions = {
      method,
      headers,
      credentials: "include",
      redirect: "follow",
    };

    if (body !== undefined) {
      fetchOptions.body = body;
    }

    return {
      url,
      fetchOptions,
      timeoutMs,
      responseType,
    };
  }

  function isLikelyBinaryContentType(contentType) {
    const ct = String(contentType || "").toLowerCase();
    if (!ct) return false;
    if (
      ct.startsWith("text/") ||
      ct.includes("json") ||
      ct.includes("xml") ||
      ct.includes("javascript") ||
      ct.includes("ecmascript") ||
      ct.includes("x-www-form-urlencoded")
    ) {
      return false;
    }
    return (
      ct.startsWith("image/") ||
      ct.startsWith("audio/") ||
      ct.startsWith("video/") ||
      ct.includes("octet-stream") ||
      ct.includes("pdf") ||
      ct.includes("zip") ||
      ct.includes("gzip")
    );
  }

  async function executeFetch(command, options = {}) {
    const executedIn = options.executedIn || "unknown";
    const fetchFn = options.fetchImpl || fetch;
    let prepared;

    try {
      prepared = prepareFetchRequest(command, options);
    } catch (err) {
      return {
        ok: false,
        status: 0,
        status_text: "",
        url: String(command.endpoint || ""),
        redirected: false,
        headers: {},
        body: "",
        body_encoding: "utf-8",
        json: null,
        executed_in: executedIn,
        error: err && err.message ? err.message : String(err),
      };
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), prepared.timeoutMs);

    try {
      const response = await fetchFn(prepared.url, {
        ...prepared.fetchOptions,
        signal: controller.signal,
      });

      const responseHeaders = {};
      if (response.headers && typeof response.headers.forEach === "function") {
        response.headers.forEach((value, key) => {
          responseHeaders[key.toLowerCase()] = value;
        });
      }

      const contentType = responseHeaders["content-type"] || "";
      const wantBase64 =
        prepared.responseType === "base64" ||
        (prepared.responseType !== "text" &&
          isLikelyBinaryContentType(contentType));

      let body = "";
      let bodyEncoding = "utf-8";
      let parsedJson = null;

      if (prepared.fetchOptions.method !== "HEAD") {
        if (wantBase64) {
          const buf = await response.arrayBuffer();
          body = arrayBufferToBase64(buf);
          bodyEncoding = "base64";
        } else {
          body = await response.text();
          if (contentType.toLowerCase().includes("json")) {
            try {
              parsedJson = JSON.parse(body);
            } catch {
              parsedJson = null;
            }
          }
        }
      }

      return {
        ok: response.ok,
        status: response.status,
        status_text: response.statusText || "",
        url: response.url || prepared.url,
        redirected: Boolean(response.redirected),
        headers: responseHeaders,
        body,
        body_encoding: bodyEncoding,
        json: parsedJson,
        executed_in: executedIn,
        error: null,
      };
    } catch (err) {
      const isAbort = err && err.name === "AbortError";
      return {
        ok: false,
        status: 0,
        status_text: "",
        url: prepared.url,
        redirected: false,
        headers: {},
        body: "",
        body_encoding: "utf-8",
        json: null,
        executed_in: executedIn,
        error: isAbort
          ? `Request timed out after ${prepared.timeoutMs} ms`
          : err && err.message
          ? err.message
          : String(err),
      };
    } finally {
      clearTimeout(timer);
    }
  }

  function wsUrlToProbeUrl(wsUrl) {
    if (typeof wsUrl !== "string" || !wsUrl.trim()) {
      return null;
    }
    try {
      const parsed = new URL(wsUrl.trim());
      if (parsed.protocol !== "ws:" && parsed.protocol !== "wss:") {
        return null;
      }
      parsed.protocol = parsed.protocol === "wss:" ? "https:" : "http:";
      parsed.pathname = "/status";
      parsed.search = "";
      parsed.hash = "";
      return parsed.toString();
    } catch {
      return null;
    }
  }

  const exported = {
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT_MS,
    isAllowedCodeforcesUrl,
    resolveEndpointUrl,
    appendQueryParams,
    extractCustomReferer,
    extractCsrfFromHtml,
    extractHandleFromHtml,
    prepareFetchRequest,
    executeFetch,
    wsUrlToProbeUrl,
  };

  root.CFBridgeUtils = exported;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = exported;
  }
})(typeof globalThis !== "undefined" ? globalThis : self);
