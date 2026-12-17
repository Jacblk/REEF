import { createRequire } from "node:module";
import { expect, it } from "vitest";

const require = createRequire(import.meta.url);
const { namesAtRequestCalls } = require("../scripts/renderer-actions.cjs") as {
  namesAtRequestCalls: (source: string) => string[][];
};

it("records every known name when a finite union is forwarded", () => {
  expect(namesAtRequestCalls(`
    function request(action: string) {}
    type Work = "run" | "resume";
    function send(action: Work) { request(action); }
    function closed<A extends "lookup" | "read">(action: A) { request(action); }
    function direct() { request("snapshot"); }
  `)).toEqual([["run", "resume"], ["lookup", "read"], ["snapshot"]]);
});

it("rejects a plain string and a type parameter constrained only to string", () => {
  expect(() => namesAtRequestCalls(`
    function request(action: string) { request(action); }
  `)).toThrow(/finite action type/);
  expect(() => namesAtRequestCalls(`
    function request(action: string) {}
    function open<A extends string>(action: A) { request(action); }
  `)).toThrow(/finite action type/);
  expect(() => namesAtRequestCalls(`
    function request(action: string) {}
    function mixed(action: "run" | string) { request(action); }
  `)).toThrow(/finite action type/);
});
