import assert from "node:assert/strict";
import { test } from "node:test";
import { writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
// @ts-expect-error Node needs the .ts extension; the Next.js build does not allow it.
import * as core from "./core.ts";

const { LIMITS, compactForModel, normalizePath, prepareTool, runAgent, zipFiles } = core as typeof import("./core");
type Msg = import("./core").ChatMessage;
type Req = import("./core").ApprovalRequest;

const sse = (...chunks: unknown[]) => chunks.map((c) => `data: ${typeof c === "string" ? c : JSON.stringify(c)}\n\n`).join("");
const text = (content: string) => sse({ choices: [{ delta: { content }, finish_reason: "stop" }] }, "[DONE]");
const call = (name: string, args: unknown, id = "c1") => {
  const raw = JSON.stringify(args);
  return sse(
    { choices: [{ delta: { tool_calls: [{ index: 0, id, function: { name, arguments: raw.slice(0, 5) } }] } }] },
    { choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: raw.slice(5) } }] }, finish_reason: "tool_calls" }] },
    "[DONE]"
  );
};

function setup(replies: Array<string | Response>, files: [string, string][] = [], decide: (r: Req) => "once" | "all" | "deny" = () => "once") {
  const state = { messages: [] as Msg[], files: new Map(files), requests: [] as { messages: Msg[] }[], notices: [] as string[], approvals: [] as Req[], abort: new AbortController() };
  const run = () =>
    runAgent({
      fetchFn: (async (_url: unknown, init: RequestInit) => {
        state.requests.push(JSON.parse(String(init.body)));
        const next = replies.shift();
        assert.ok(next, "unexpected extra model request");
        return typeof next === "string" ? new Response(next, { headers: { "x-router-model": "m", "x-router-provider": "p" } }) : next;
      }) as typeof fetch,
      endpoint: "/x", model: "auto", messages: [{ role: "user", content: "go" }], files: state.files, signal: state.abort.signal, retryDelayMs: 0,
      approve: async (r) => { state.approvals.push(r); return decide(r); },
      onMessages: (m) => { state.messages = m; }, onFiles: (f) => { state.files = f; },
      onText: () => {}, onStep: () => {}, onNotice: (n) => state.notices.push(n),
    });
  return { state, run };
}

test("unsafe and secret paths are refused", () => {
  for (const p of ["../a", "a/../../b", "/etc/passwd", "C:\\x", "", ".env", "a/.env.local", "k.pem", "id_rsa"]) assert.throws(() => normalizePath(p), p);
  assert.equal(normalizePath("./src\\a.ts"), "src/a.ts");
  assert.equal(normalizePath(".env.example"), ".env.example");
});

test("bad tool arguments never produce a change", () => {
  const files = new Map([["a.txt", "x x"]]);
  for (const [name, args] of [["write_file", "{bad"], ["write_file", '{"path":"a.txt"}'], ["edit_file", '{"path":"a.txt","old_text":"x","new_text":"y"}'], ["shell", "{}"]]) {
    const r = prepareTool(files, name, args);
    assert.ok(!("change" in r));
    assert.match(r.output, /^Error/);
  }
});

test("edits treat $ patterns literally", () => {
  const r = prepareTool(new Map([["a", "cost"]]), "edit_file", '{"path":"a","old_text":"cost","new_text":"$& $1"}');
  assert.ok("change" in r && r.change.after === "$& $1");
});

test("an approved edit is applied and the loop continues", async () => {
  const { state, run } = setup([call("edit_file", { path: "a.py", old_text: "1", new_text: "2" }), text("done")], [["a.py", "x = 1"]]);
  await run();
  assert.equal(state.files.get("a.py"), "x = 2");
  assert.deepEqual(state.messages.map((m) => m.role), ["user", "assistant", "tool", "assistant"]);
  assert.equal(state.requests.length, 2);
  assert.ok(!JSON.stringify(state.requests).includes('"via"'));
});

test("a denied change is not applied", async () => {
  const { state, run } = setup([call("write_file", { path: "a", content: "new" }), text("ok")], [["a", "old"]], () => "deny");
  await run();
  assert.equal(state.files.get("a"), "old");
  assert.match(state.messages[2].content, /denied/);
});

test("a stream that breaks mid-tool is discarded, retried, and applied once", async () => {
  const broken = sse({ choices: [{ delta: { tool_calls: [{ index: 0, id: "z", function: { name: "write_file", arguments: '{"path":"a","content":"bad"}' } }] } }] }, { error: { message: "model died" } }, "[DONE]");
  const { state, run } = setup([broken, call("write_file", { path: "a", content: "good" }), text("ok")]);
  await run();
  assert.equal(state.files.get("a"), "good");
  assert.equal(state.approvals.length, 1);
  assert.equal(state.notices.length, 1);
});

test("a stream cut off before [DONE] is retried, with a limit", async () => {
  const cut = sse({ choices: [{ delta: { content: "half" } }] });
  const { state, run } = setup([cut, cut, cut]);
  await assert.rejects(run(), /ended early/);
  assert.equal(state.requests.length, LIMITS.maxRetries + 1);
});

test("router errors that already used every fallback are not repeated", async () => {
  const { state, run } = setup([Response.json({ error: { message: "all failed" } }, { status: 503 })]);
  await assert.rejects(run(), /503: all failed/);
  assert.equal(state.requests.length, 1);
});

test("stopping during approval changes nothing but still answers the tool call", async () => {
  const s = setup([call("write_file", { path: "a", content: "x" })], [], () => { s.state.abort.abort(); return "once"; });
  await s.run();
  assert.equal(s.state.files.size, 0);
  assert.equal(s.state.messages.at(-1)?.role, "tool");
});

test("compaction never starts with an orphaned tool result", () => {
  const long = "x".repeat(20_000);
  const messages: Msg[] = [{ role: "user", content: "task" }];
  for (let i = 0; i < 8; i++) messages.push({ role: "assistant", content: "", tool_calls: [{ id: `${i}`, type: "function", function: { name: "read_file", arguments: "{}" } }] }, { role: "tool", tool_call_id: `${i}`, name: "read_file", content: long });
  for (const m of [messages, messages.slice(0, -1)]) {
    const out = compactForModel(m);
    assert.equal(out[0].role, "user");
    assert.match(out[0].content, /user: task/);
    assert.notEqual(out[1].role, "tool");
  }
});

test("the zip opens in a standard zip reader", (t) => {
  const file = join(mkdtempSync(join(tmpdir(), "zip-")), "w.zip");
  writeFileSync(file, zipFiles(new Map([["src/a.txt", "héllo"], ["b.txt", ""]])));
  let out: string;
  try {
    out = execFileSync("python", ["-X", "utf8", "-c", "import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);assert z.testzip() is None;print([(n,z.read(n).decode()) for n in z.namelist()])", file], { encoding: "utf8" });
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return t.skip("python is not installed");
    throw err;
  }
  assert.match(out, /\('src\/a.txt', 'héllo'\), \('b.txt', ''\)/);
});
