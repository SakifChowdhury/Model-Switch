"use client";

import React, { useEffect, useRef, useState } from "react";
import { Bot, Check, Download, FileText, FolderUp, Loader2, Send, Shuffle, Square, Trash2, Wrench, X } from "lucide-react";
import { apiClient } from "@/lib/api/client";
import {
  ApprovalRequest,
  ChatMessage,
  Decision,
  LIMITS,
  StepInfo,
  Workspace,
  isIgnoredPath,
  normalizePath,
  runAgent,
  zipFiles,
} from "@/lib/harness/core";

const STORAGE_KEY = "model-switcher-web-harness";
const SAMPLE: [string, string][] = [
  ["AGENTS.md", "# Sample shop\n\nSmall Python example. Keep functions short and typed.\n"],
  ["shop.py", "def total(prices: list[float], discount: float = 0) -> float:\n    \"\"\"Return the total after a percentage discount.\"\"\"\n    return sum(prices) - discount\n"],
  ["test_shop.py", "from shop import total\n\n\ndef test_discount():\n    assert total([50, 50], discount=10) == 90\n    assert total([100, 100], discount=10) == 180\n"],
];
const BUTTON =
  "inline-flex items-center justify-center gap-1.5 rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40";

interface Pending {
  request: ApprovalRequest;
  resolve: (decision: Decision) => void;
}

function changedLines(before: string, after: string) {
  const a = before ? before.split("\n") : [];
  const b = after ? after.split("\n") : [];
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  return { line: start + 1, removed: a.slice(start, a.length - end), added: b.slice(start, b.length - end) };
}

function Diff({ request }: { request: ApprovalRequest }) {
  const { line, removed, added } = changedLines(request.before, request.after);
  return (
    <div className="max-h-72 overflow-auto rounded border border-zinc-800 bg-zinc-950 p-2 font-mono text-xs whitespace-pre">
      <div className="text-zinc-500">Line {line}</div>
      {removed.map((l, i) => <div key={`r${i}`} className="text-rose-300">- {l}</div>)}
      {added.map((l, i) => <div key={`a${i}`} className="text-emerald-300">+ {l}</div>)}
      {!removed.length && !added.length && <div className="text-zinc-500">No text changes</div>}
    </div>
  );
}

function Message({ message }: { message: ChatMessage }) {
  if (message.role === "tool") {
    return (
      <details className="rounded border border-zinc-800 bg-zinc-900/40 px-3 py-2 text-xs text-zinc-400">
        <summary className="cursor-pointer font-mono">Result: {message.name}</summary>
        <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap">{message.content}</pre>
      </details>
    );
  }
  const isUser = message.role === "user";
  return (
    <div className={`rounded-lg border p-3 text-sm ${isUser ? "ml-10 border-zinc-700 bg-zinc-800/60" : "border-zinc-800 bg-zinc-900/60"}`}>
      {!isUser && message.via && <div className="mb-1 font-mono text-[11px] text-emerald-400">{message.via}</div>}
      {message.content && <div className="whitespace-pre-wrap break-words">{message.content}</div>}
      {message.tool_calls?.map((t) => (
        <div key={t.id} className="mt-1 flex items-center gap-1.5 font-mono text-xs text-zinc-400">
          <Wrench className="h-3 w-3" /> {t.function.name}
        </div>
      ))}
    </div>
  );
}

export default function HarnessPage() {
  const [files, setFiles] = useState<Workspace>(new Map());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [models, setModels] = useState<string[]>(["auto"]);
  const [model, setModel] = useState("auto");
  const [selected, setSelected] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [steps, setSteps] = useState<StepInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const uploadRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    async function load() {
      try {
        const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
        if (saved) {
          setFiles(new Map(saved.files));
          setMessages(saved.messages);
        }
      } catch {
        setNotice("The saved session could not be read, so this is a new one.");
      }
      setLoaded(true);
      try {
        const list = await apiClient<{ data: { id: string }[] }>("/v1/models");
        setModels(list.data.map((m) => m.id));
      } catch (err) {
        setError(`Could not load models: ${err instanceof Error ? err.message : "unknown error"}`);
      }
    }
    void load();
    return () => abortRef.current?.abort();
  }, []);

  useEffect(() => {
    // Save only between turns, so a reload never restores a half-finished tool call.
    if (!loaded || busy) return;
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ files: [...files], messages }));
    } catch {
      console.warn("Web Harness: this session is too large to save in the browser.");
    }
  }, [loaded, busy, files, messages]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "nearest" });
  }, [messages, streaming, pending]);

  async function addFiles(list: FileList) {
    const next = new Map(files);
    let skipped = 0;
    for (const file of Array.from(list)) {
      const relative = file.webkitRelativePath.split("/").slice(1).join("/") || file.name;
      try {
        const path = normalizePath(relative);
        if (isIgnoredPath(path)) continue;
        if (file.size > LIMITS.maxFileChars || (!next.has(path) && next.size >= LIMITS.maxFiles)) throw new Error("limit");
        const content = await file.text();
        if (content.includes("\0")) throw new Error("binary");
        next.set(path, content);
      } catch {
        skipped++;
      }
    }
    setFiles(next);
    setNotice(skipped ? `${skipped} file(s) skipped: secret, binary, too large, or over the ${LIMITS.maxFiles}-file limit.` : "");
  }

  function decide(decision: Decision) {
    pending?.resolve(decision);
    setPending(null);
  }

  function stop() {
    abortRef.current?.abort();
    decide("deny");
  }

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    const next: ChatMessage[] = [...messages, { role: "user", content: text }];
    const abort = new AbortController();
    abortRef.current = abort;
    setMessages(next);
    setInput("");
    setBusy(true);
    setError("");
    setNotice("");
    setSteps([]);
    try {
      await runAgent({
        fetchFn: window.fetch.bind(window),
        endpoint: "/api/proxy/v1/chat/completions",
        model,
        messages: next,
        files,
        signal: abort.signal,
        approve: (request) => new Promise((resolve) => setPending({ request, resolve })),
        onMessages: setMessages,
        onFiles: setFiles,
        onText: setStreaming,
        onStep: (info) => setSteps((prev) => [...prev, info]),
        onNotice: setNotice,
      });
      if (abort.signal.aborted) setNotice("Stopped.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The agent failed.");
    } finally {
      setStreaming("");
      setPending(null);
      setBusy(false);
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([zipFiles(files)], { type: "application/zip" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "workspace.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1_000);
  }

  function clearAll() {
    if (!window.confirm("Delete this conversation and all workspace files from this browser?")) return;
    setFiles(new Map());
    setMessages([]);
    setSelected(null);
    setSteps([]);
    setNotice("");
    setError("");
  }

  const switches = steps.filter((s) => s.fallback).length;
  const last = steps.at(-1);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-zinc-800 pb-4">
        <div>
          <h1 className="font-mono text-xl font-bold">WEB HARNESS</h1>
          <p className="mt-1 text-xs text-zinc-400">
            A coding agent that edits files in this browser. It can&apos;t run commands. Prompts and files it reads are sent to AI providers.
          </p>
        </div>
        <label className="text-xs text-zinc-400">
          Model{" "}
          <select value={model} onChange={(e) => setModel(e.target.value)} disabled={busy} className="max-w-64 rounded border border-zinc-700 bg-zinc-900 px-2 py-1.5 text-zinc-200">
            {models.map((id) => <option key={id} value={id}>{id === "auto" ? "Auto (switches models)" : id}</option>)}
          </select>
        </label>
      </div>

      <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
        <section aria-label="Workspace files" className="h-fit space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/40 p-3">
          <div className="grid grid-cols-2 gap-2">
            <button className={BUTTON} disabled={busy} onClick={() => uploadRef.current?.click()}><FolderUp className="h-3.5 w-3.5" /> Add folder</button>
            <button className={BUTTON} disabled={busy} onClick={() => setFiles(new Map([...files, ...SAMPLE]))}><FileText className="h-3.5 w-3.5" /> Sample</button>
            <button className={BUTTON} disabled={!files.size} onClick={download}><Download className="h-3.5 w-3.5" /> Download</button>
            <button className={BUTTON} disabled={busy || (!files.size && !messages.length)} onClick={clearAll}><Trash2 className="h-3.5 w-3.5" /> Clear</button>
          </div>
          <input
            ref={(el) => { uploadRef.current = el; el?.setAttribute("webkitdirectory", ""); }}
            type="file" multiple hidden aria-label="Add folder"
            onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }}
          />
          <ul className="max-h-80 overflow-auto font-mono text-xs">
            {[...files.keys()].sort().map((path) => (
              <li key={path}>
                <button onClick={() => setSelected(selected === path ? null : path)} className={`w-full truncate rounded px-2 py-1 text-left hover:bg-zinc-800 ${selected === path ? "bg-zinc-800 text-emerald-300" : "text-zinc-300"}`}>{path}</button>
              </li>
            ))}
            {!files.size && <li className="p-2 text-zinc-500">No files yet. Add a folder or try the sample.</li>}
          </ul>
        </section>

        <section aria-label="Conversation" className="min-w-0 space-y-3">
          {selected && files.has(selected) && (
            <div className="rounded-lg border border-zinc-800 bg-zinc-950">
              <div className="flex justify-between border-b border-zinc-800 px-3 py-2 font-mono text-xs">
                {selected}
                <button aria-label="Close file" onClick={() => setSelected(null)}><X className="h-3.5 w-3.5" /></button>
              </div>
              <pre className="max-h-80 overflow-auto p-3 text-xs">{files.get(selected)}</pre>
            </div>
          )}

          {!messages.length && (
            <div className="rounded-lg border border-dashed border-zinc-800 p-8 text-center text-sm text-zinc-400">
              <Bot className="mx-auto mb-2 h-6 w-6" />
              Load the sample, then ask: &quot;Find and fix the bug in shop.py&quot;.
            </div>
          )}
          {messages.map((m, i) => <Message key={i} message={m} />)}
          {streaming && <Message message={{ role: "assistant", content: streaming }} />}

          {pending && (
            <div role="alertdialog" aria-label="Approve file change" className="space-y-3 rounded-lg border border-amber-700 bg-amber-950/20 p-3">
              <div className="text-sm">The agent wants to {pending.request.before ? "change" : "create"} <code>{pending.request.path}</code></div>
              <Diff request={pending.request} />
              <div className="flex flex-wrap gap-2">
                <button className={BUTTON} onClick={() => decide("once")}><Check className="h-3.5 w-3.5" /> Allow once</button>
                <button className={BUTTON} onClick={() => decide("all")}>Allow all until it finishes</button>
                <button className={BUTTON} onClick={() => decide("deny")}><X className="h-3.5 w-3.5" /> Deny</button>
              </div>
            </div>
          )}

          <div aria-live="polite" className="space-y-1 text-xs">
            {busy && !pending && <div className="flex items-center gap-2 text-zinc-400"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Working...</div>}
            {notice && <div className="text-amber-300">{notice}</div>}
            {error && <div className="text-rose-300">{error}</div>}
            {last && (
              <div className="flex flex-wrap items-center gap-2 font-mono text-zinc-400">
                {last.model} · {steps.length} model step(s) this turn
                {switches > 0 && <span className="inline-flex items-center gap-1 text-amber-300"><Shuffle className="h-3 w-3" /> switched models on {switches} step(s)</span>}
              </div>
            )}
          </div>

          <form onSubmit={send} className="flex gap-2">
            <textarea
              aria-label="Message" value={input} rows={2} placeholder="What should the agent do?"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }}
              className="flex-1 resize-none rounded border border-zinc-700 bg-zinc-900 p-2.5 text-sm outline-none focus:border-emerald-600"
            />
            {busy
              ? <button type="button" className={BUTTON} onClick={stop}><Square className="h-3.5 w-3.5" /> Stop</button>
              : <button type="submit" className={BUTTON} disabled={!input.trim()}><Send className="h-3.5 w-3.5" /> Send</button>}
          </form>
          <div ref={bottomRef} />
        </section>
      </div>
    </div>
  );
}
