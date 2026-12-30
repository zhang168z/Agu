import test from "node:test";
import assert from "node:assert/strict";
import { resolveAsofValue } from "./asof.ts";

test("latest mode returns current ISO timestamp", () => {
  const fixedNow = new Date("2026-12-28T15:00:00.000Z");
  assert.equal(
    resolveAsofValue("latest", "2026-12-25", "15:30", fixedNow),
    "2026-12-28T15:00:00.000Z",
  );
});

test("pit mode returns Shanghai timezone cutoff", () => {
  const fixedNow = new Date("2026-12-28T15:00:00.000Z");
  assert.equal(
    resolveAsofValue("pit", "2026-12-25", "15:30", fixedNow),
    "2026-12-25T15:30:00+08:00",
  );
});

test("pit mode falls back when date or time is cleared", () => {
  const fixedNow = new Date("2026-12-28T15:00:00.000Z");
  assert.equal(
    resolveAsofValue("pit", "", "", fixedNow),
    "2026-12-28T15:30:00+08:00",
  );
});
