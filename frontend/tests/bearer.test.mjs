// node --experimental-strip-types --test tests/bearer.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { bearerRequest } from "../lib/bearer.ts";

test("sends the Bearer token to the given API path", async () => {
  let seen;
  const fake = async (url, init) => {
    seen = { url, init };
    return { ok: true, json: async () => ({ cases: [] }) };
  };
  await bearerRequest("http://api", "/api/v1/reviewer/cases", async () => "t", {}, fake);
  assert.equal(seen.url, "http://api/api/v1/reviewer/cases");
  assert.equal(seen.init.headers.Authorization, "Bearer t");
});

test("does not call the API without a token", async () => {
  const fake = async () => assert.fail("fetch must not run");
  await assert.rejects(bearerRequest("", "/x", async () => null, {}, fake), { status: 401 });
});

test("surfaces the server status", async () => {
  const fake = async () => ({ ok: false, status: 409, json: async () => ({ detail: "Reload" }) });
  await assert.rejects(bearerRequest("", "/x", async () => "t", {}, fake), { status: 409 });
});
