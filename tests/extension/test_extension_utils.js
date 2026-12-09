"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const utils = require("../../extension/request_utils.js");

test("isAllowedCodeforcesUrl permits codeforces HTTPS origins and blocks others", () => {
  assert.equal(utils.isAllowedCodeforcesUrl("https://codeforces.com/api/user.info"), true);
  assert.equal(utils.isAllowedCodeforcesUrl("https://m1.codeforces.com/enter"), true);
  assert.equal(utils.isAllowedCodeforcesUrl("https://polygon.codeforces.com/login"), true);

  assert.equal(utils.isAllowedCodeforcesUrl("http://codeforces.com/"), false);
  assert.equal(utils.isAllowedCodeforcesUrl("https://evil.com/"), false);
  assert.equal(utils.isAllowedCodeforcesUrl("https://codeforces.com.evil.com/"), false);
  assert.equal(utils.isAllowedCodeforcesUrl("not-a-url"), false);
});

test("resolveEndpointUrl resolves relative paths and prevents bypasses", () => {
  assert.equal(
    utils.resolveEndpointUrl("/api/user.info?handles=tourist"),
    "https://codeforces.com/api/user.info?handles=tourist"
  );
  assert.equal(
    utils.resolveEndpointUrl("contest/1/problem/A"),
    "https://codeforces.com/contest/1/problem/A"
  );
  assert.equal(
    utils.resolveEndpointUrl("https://m2.codeforces.com/standings"),
    "https://m2.codeforces.com/standings"
  );

  assert.throws(() => utils.resolveEndpointUrl("//evil.com/steal"), /Blocked endpoint/);
  assert.throws(() => utils.resolveEndpointUrl("https://example.com/"), /Blocked endpoint/);
  assert.throws(() => utils.resolveEndpointUrl("   "), /non-empty string/);
});

test("prepareFetchRequest encodes GET dict data as query params", () => {
  const prep = utils.prepareFetchRequest({
    endpoint: "/api/user.info",
    method: "GET",
    data: { handles: "tourist;Petr", checkHistoricHandles: false },
  });

  assert.equal(prep.fetchOptions.method, "GET");
  assert.equal(prep.fetchOptions.body, undefined);
  assert.equal(
    prep.url,
    "https://codeforces.com/api/user.info?handles=tourist%3BPetr&checkHistoricHandles=false"
  );
});

test("prepareFetchRequest rejects raw string body on GET", () => {
  assert.throws(
    () =>
      utils.prepareFetchRequest({
        endpoint: "/api/user.info",
        method: "GET",
        data: "raw=1",
      }),
    /cannot include a raw string body/
  );
});

test("prepareFetchRequest defaults POST object data to form-urlencoded and injects CSRF", () => {
  const prep = utils.prepareFetchRequest(
    {
      endpoint: "/data/customtest",
      method: "POST",
      data: { action: "check", sourceCode: "int main(){}" },
      include_csrf: true,
    },
    { csrfToken: "deadbeef1234" }
  );

  assert.equal(prep.fetchOptions.method, "POST");
  assert.equal(
    prep.fetchOptions.headers["Content-Type"],
    "application/x-www-form-urlencoded; charset=UTF-8"
  );
  assert.equal(prep.fetchOptions.headers["X-Csrf-Token"], "deadbeef1234");
  const bodyParams = new URLSearchParams(prep.fetchOptions.body);
  assert.equal(bodyParams.get("action"), "check");
  assert.equal(bodyParams.get("sourceCode"), "int main(){}");
  assert.equal(bodyParams.get("csrf_token"), "deadbeef1234");
});

test("prepareFetchRequest supports JSON and multipart file uploads", () => {
  const jsonPrep = utils.prepareFetchRequest({
    endpoint: "/api/custom",
    method: "POST",
    data: { a: 1, b: "two" },
    data_type: "json",
  });
  assert.equal(
    jsonPrep.fetchOptions.headers["Content-Type"],
    "application/json; charset=UTF-8"
  );
  assert.equal(jsonPrep.fetchOptions.body, JSON.stringify({ a: 1, b: "two" }));

  const multiPrep = utils.prepareFetchRequest({
    endpoint: "/contest/1/submit",
    method: "POST",
    data_type: "multipart",
    headers: { "Content-Type": "multipart/form-data" },
    data: {
      problemIndex: "A",
      sourceFile: {
        __file__: true,
        filename: "sol.cpp",
        content: "int main() {}",
        mime_type: "text/plain",
      },
    },
  });
  assert.equal(multiPrep.fetchOptions.headers["Content-Type"], undefined);
  assert.ok(multiPrep.fetchOptions.body instanceof FormData);
  assert.equal(multiPrep.fetchOptions.body.get("problemIndex"), "A");
  const uploaded = multiPrep.fetchOptions.body.get("sourceFile");
  assert.equal(uploaded.name, "sol.cpp");
});

test("executeFetch handles JSON, binary base64, and HTML CSRF extraction", async () => {
  const mockJsonFetch = async (url, init) => {
    assert.equal(url, "https://codeforces.com/api/user.info?handles=tourist");
    assert.equal(init.credentials, "include");
    return new Response(JSON.stringify({ status: "OK", result: [{ handle: "tourist" }] }), {
      status: 200,
      statusText: "OK",
      headers: { "Content-Type": "application/json;charset=UTF-8" },
    });
  };

  const jsonRes = await utils.executeFetch(
    { endpoint: "/api/user.info", method: "GET", data: { handles: "tourist" } },
    { fetchImpl: mockJsonFetch, executedIn: "content_script" }
  );
  assert.equal(jsonRes.ok, true);
  assert.equal(jsonRes.status, 200);
  assert.equal(jsonRes.executed_in, "content_script");
  assert.deepEqual(jsonRes.json, { status: "OK", result: [{ handle: "tourist" }] });

  const mockBinFetch = async () =>
    new Response(new Uint8Array([1, 2, 3, 4]), {
      status: 200,
      headers: { "Content-Type": "application/octet-stream" },
    });
  const binRes = await utils.executeFetch(
    { endpoint: "/favicon.ico", method: "GET" },
    { fetchImpl: mockBinFetch, executedIn: "background" }
  );
  assert.equal(binRes.body_encoding, "base64");
  assert.equal(binRes.body, "AQIDBA==");

  const html = '<meta name="X-Csrf-Token" content="abc987def" /><script>var handle = "tourist";</script>';
  assert.equal(utils.extractCsrfFromHtml(html), "abc987def");
  assert.equal(utils.extractHandleFromHtml(html), "tourist");
});

test("wsUrlToProbeUrl maps ws/wss URLs to HTTP /status probe URLs", () => {
  assert.equal(
    utils.wsUrlToProbeUrl("ws://127.0.0.1:8765/ws"),
    "http://127.0.0.1:8765/status"
  );
  assert.equal(
    utils.wsUrlToProbeUrl("wss://localhost:9443/custom"),
    "https://localhost:9443/status"
  );
  assert.equal(utils.wsUrlToProbeUrl("http://127.0.0.1:8765/ws"), null);
  assert.equal(utils.wsUrlToProbeUrl("not-a-url"), null);
});

test("extractCustomReferer validates Codeforces URLs and prepareFetchRequest strips Referer header", () => {
  const ref = "https://codeforces.com/group/uBT8fo9vzz/contest/658045/standings/groupmates/true";
  assert.equal(utils.extractCustomReferer({ Accept: "*/*", Referer: ref }), ref);
  assert.equal(utils.extractCustomReferer({ referer: "https://evil.com/x" }), null);

  const prep = utils.prepareFetchRequest({
    endpoint: "/api/contest.status",
    method: "GET",
    params: { contestId: "658045", from: "1", count: "5000" },
    headers: { Accept: "*/*", Referer: ref },
  });
  assert.equal(
    prep.url,
    "https://codeforces.com/api/contest.status?contestId=658045&from=1&count=5000"
  );
  assert.equal(prep.fetchOptions.headers.Accept, "*/*");
  assert.equal(prep.fetchOptions.headers.Referer, undefined);
});
