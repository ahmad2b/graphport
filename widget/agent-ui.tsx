// MCP App that renders a LangGraph agent's own generative UI (the components in its ui.tsx,
// pushed with push_ui_message) inside ChatGPT / Claude.
//
// It reuses LangGraph's LoadExternalComponent unchanged. That component needs:
//   1. window globals LGUI_REQUIRE / LGUI_EXT_STORE  -> set by importing "@langchain/langgraph-sdk/react-ui"
//   2. the agent's UI bundle                          -> inlined by the server (an iframe can't load /ui/... from the agent server)
//   3. a `stream` object                              -> a stand-in built from MCP tool results; submit() calls MCP tools
import * as React from "react";
import { createRoot } from "react-dom/client";
import { LoadExternalComponent } from "@langchain/langgraph-sdk/react-ui";
import { App } from "@modelcontextprotocol/ext-apps";

type UIMessage = { type: "ui"; id: string; name: string; props: Record<string, unknown>; metadata?: Record<string, unknown> };
type Interrupt = { id?: string; value?: any };
interface ThreadView {
  thread_id: string;
  graph_id?: string;
  assistant_id?: string; // the assistant that ran it: answers go to the same one
  run_id?: string;
  run_status?: string; // pending | running | success | error | ...
  next?: string[];
  status?: string; // idle | busy | interrupted | error
  values?: Record<string, any>;
  interrupts?: Interrupt[];
  error?: string;
  superseded?: boolean; // a newer run has started on this thread: this view is out of date
}

const app = new App({ name: "graphport-agent-ui", version: "0.1.0" });

/** Still working: the run hasn't finished (it outlasted the tool call's wait). */
const isBusy = (v: ThreadView) => v.status === "busy" || v.run_status === "pending" || v.run_status === "running";

/** Run each inlined agent bundle once, after LGUI_REQUIRE exists (the bundle requires React at load). */
function loadAgentBundles() {
  // The agent's CSS also goes at page level: browsers ignore @property rules (Tailwind v4 uses them
  // for shadows, borders, rings) inside shadow roots. LangGraph's own frontends get away with it
  // because their page-level Tailwind defines them.
  document.querySelectorAll<HTMLScriptElement>('script[type="application/json"][data-lgui-css]').forEach((holder) => {
    const style = document.createElement("style");
    style.textContent = JSON.parse(holder.textContent ?? '""');
    document.head.appendChild(style);
  });
  document.querySelectorAll<HTMLScriptElement>('script[type="application/json"][data-lgui-graph]').forEach((holder) => {
    const s = document.createElement("script");
    s.textContent = JSON.parse(holder.textContent ?? '""');
    document.head.appendChild(s);
  });
}

const cssFor = (graph: string): string => {
  const holder = document.querySelector<HTMLScriptElement>(`script[type="application/json"][data-lgui-css="${CSS.escape(graph)}"]`);
  return holder ? JSON.parse(holder.textContent ?? '""') : "";
};

const jsName = (graph: string) => `__LGUI_${graph.replace(/[^a-zA-Z0-9]/g, "_")}`;

/** Whether the agent's ui.tsx exports a component called `name`. LangGraph's bundle only exposes
 *  render(name, shadowRootId), which hands the component (or undefined) to the shared store's
 *  respond(); so render into a throwaway shadow root and catch that hand-off. */
const componentCache = new Map<string, boolean>();
function hasComponent(graph: string, name: string): boolean {
  const key = `${graph}\u0000${name}`;
  if (componentCache.has(key)) return componentCache.get(key)!;
  const bundle = (window as any)[jsName(graph)];
  const store = (window as any)[Symbol.for("LGUI_EXT_STORE")];
  let found = false;
  if (bundle?.render && store?.respond) {
    const id = `gp-probe-${Math.random().toString(36).slice(2)}`;
    const host = document.createElement("div");
    host.id = id;
    host.style.display = "none";
    host.attachShadow({ mode: "open" });
    document.body.appendChild(host);
    const respond = store.respond;
    store.respond = function (this: unknown, sid: string, comp: unknown, el: unknown) {
      if (sid === id) return void (found = comp != null);
      return respond.call(this, sid, comp, el);
    };
    try {
      bundle.render(name, id);
    } catch {
      found = false;
    } finally {
      store.respond = respond;
      host.remove();
    }
  }
  componentCache.set(key, found);
  return found;
}

/** The agent's last text reply in a thread view ("" if its last AI message has no text). */
function lastReply(v: ThreadView): string {
  const msgs = (v.values?.messages ?? []) as Array<{ type?: string; role?: string; content?: unknown }>;
  const last = [...msgs].reverse().find((m) => m.type === "ai" || m.role === "assistant");
  const c = last?.content;
  if (typeof c === "string") return c.trim();
  if (Array.isArray(c)) return c.map((p: any) => (typeof p === "string" ? p : p?.type === "text" ? p.text : "")).join("").trim();
  return "";
}

/** How the agent's run ended, for the model: its last text reply, or, when it ended on a tool's
 *  result (a tool with return_direct, like a trip being created), that result. */
function finalResult(v: ThreadView): string {
  const msgs = (v.values?.messages ?? []) as Array<{ type?: string; content?: unknown }>;
  const last = msgs[msgs.length - 1];
  if (last?.type === "tool") return typeof last.content === "string" ? last.content : JSON.stringify(last.content);
  return lastReply(v);
}

/** The agent's reply with basic Markdown (bold, bullets, line breaks), built as React nodes so
 *  nothing in the text can inject HTML. */
function Markdownish({ text }: { text: string }) {
  const inline = (line: string) =>
    line.split(/(\*\*[^*]+\*\*)/g).map((part, i) => (part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : part));
  return (
    <>
      {text.split("\n").map((line, i) => {
        const bullet = /^(\s*)[-*] (.*)$/.exec(line);
        if (bullet) return <div key={i} style={{ paddingLeft: 12 + bullet[1].length * 6 }}>• {inline(bullet[2])}</div>;
        return line.trim() ? <div key={i}>{inline(line)}</div> : <div key={i} style={{ height: 6 }} />;
      })}
    </>
  );
}

/** What the user just did in the card, in their own voice ("I picked Lisbon, Portugal."), from
 *  what the card sends: a resume value, or a command/input carrying the user's message. */
function describeAction(input: Record<string, unknown> | null, command?: Record<string, any>): string {
  const userText = (msgs: unknown) =>
    Array.isArray(msgs) ? [...msgs].reverse().find((m: any) => m?.type === "human" || m?.role === "user")?.content : undefined;
  if (command && "resume" in command) {
    const r = command.resume;
    if (typeof r === "string") return `I answered: ${r}`;
    if (r && typeof r === "object") {
      if (typeof r.query === "string" && Object.keys(r).length === 1) return `I searched for "${r.query}".`;
      if (Array.isArray(r.selected)) return r.selected.length ? `I picked ${r.selected.join(", ")}.` : "I skipped this step.";
      if (r.start_date && r.end_date) return `I chose ${r.start_date} to ${r.end_date}.`;
      const label = r.label ?? r.name ?? r.title;
      if (typeof label === "string") return `I picked ${label}.`;
      if (typeof r.action === "string") return `I chose "${r.action}".`;
    }
  }
  const text = userText(command?.update?.messages) ?? userText(input?.messages);
  return typeof text === "string" && text ? text : "I made my choice in the card.";
}

/** A pause's question in a few words (for the card and for the model). */
function questionOf(value: any): string {
  if (typeof value === "string") return value;
  if (value && typeof value === "object") {
    for (const k of ["title", "question", "summary", "data", "message", "prompt"]) if (typeof value[k] === "string") return value[k];
    if (typeof value.type === "string") return `the "${value.type}" step`;
  }
  return "a decision";
}

type Handlers = {
  onView: (v: ThreadView) => void;
  onSuperseded: () => void;
  onCardRun: (v: ThreadView) => void;
  onAction: (text: string) => void;
  onError: (message: string) => void;
};

/** The `stream` LoadExternalComponent and useStreamContext() expect, backed by MCP. `interrupt` is
 *  the pause this component answers: its resume is addressed to that pause by ID (LangGraph's
 *  resume map), and the server refuses it if that question is no longer open. */
function makeStream(view: ThreadView, h: Handlers, interrupt?: Interrupt) {
  const graph = view.graph_id ?? "";
  // `action` (what the person did, in their words) is recorded only once the call succeeds, so a
  // failed click isn't reported to the model as something that happened.
  const call = async (name: string, args: Record<string, unknown>, action?: string) => {
    try {
      const res = await app.callServerTool({ name, arguments: args });
      // A tool error is a normal result with isError set, not an exception: surface it, so the
      // component's "sending" state clears and the person sees what went wrong.
      if (res.isError) {
        const text = (res.content ?? []).map((c: any) => (c?.type === "text" ? c.text : "")).join(" ").trim();
        throw new Error(text || `${name} failed`);
      }
      const next = res.structuredContent as ThreadView | undefined;
      if (next?.superseded) return void h.onSuperseded();
      if (action) h.onAction(action);
      if (next?.thread_id && next.values !== undefined) {
        h.onView(next);
        h.onCardRun(next);
      }
      return next;
    } catch (e) {
      h.onError(e instanceof Error ? e.message : String(e));
      throw e;
    }
  };
  return {
    assistantId: view.assistant_id ?? graph,
    threadId: view.thread_id,
    values: view.values ?? {},
    messages: view.values?.messages ?? [],
    interrupt: interrupt ?? view.interrupts?.[0],
    isLoading: isBusy(view),
    error: view.error,
    // LoadExternalComponent asks the client for the component HTML; ours is already on the page.
    client: {
      "~ui": {
        getComponent: async (_namespace: string, name: string) => {
          const css = cssFor(graph);
          return `${css ? `<style>${css}</style>` : ""}<script>${jsName(graph)}.render(${JSON.stringify(name)}, "{{shadowRootId}}")</script>`;
        },
      },
    },
    // Same signature as useStream().submit: a command ({update, goto, resume}) goes through as-is.
    submit: (input: Record<string, unknown> | null, opts?: { command?: Record<string, any> }) => {
      let command = opts?.command;
      if (command && "resume" in command && interrupt?.id) command = { ...command, resume: { [interrupt.id]: command.resume } };
      return call(
        "screen_action", // the screen-only tool: hidden from the model
        {
          thread_id: view.thread_id,
          agent: view.assistant_id ?? graph, // keep the assistant that started this conversation
          ...(command ? { command } : { input: input ?? {} }),
        },
        describeAction(input, opts?.command),
      );
    },
    stop: () => (view.run_id ? call("cancel_run", { thread_id: view.thread_id, run_id: view.run_id }) : undefined),
  };
}

function AgentUI({ initial }: { initial: ThreadView | null }) {
  const [view, setView] = React.useState<ThreadView | null>(initial);
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState<string | null>(null);
  // The runs this card is about: the one its tool call returned, plus runs it starts itself (a click
  // in the card). Each chat turn gets its own card, so showing the whole thread's UI would repeat old cards.
  const [ownRuns, setOwnRuns] = React.useState<string[]>([]);
  const own = React.useCallback((v: ThreadView) => {
    const id = v.run_id;
    if (id) setOwnRuns((r) => (r.includes(id) ? r : [...r, id]));
  }, []);
  const onView = React.useCallback((v: ThreadView) => (setView(v), own(v), setErr(null)), [own]);
  // A newer run started on this thread: this card is final. Keep what it showed, stop everything.
  const onSuperseded = React.useCallback(() => setView((v) => (v ? { ...v, superseded: true } : v)), []);

  // Pauses already answered elsewhere. A host may re-render this card later from its stored tool
  // result (the spec has no state persistence yet); its pause may be long over by then, and
  // answering it again would fail. So check once, and don't offer a step that has moved on.
  const [answered, setAnswered] = React.useState<string[]>([]);

  React.useEffect(() => {
    app.ontoolresult = async (params) => {
      const sc = (params as { structuredContent?: ThreadView }).structuredContent;
      if (!sc?.thread_id) return;
      onView(sc);
      const ids = (sc.interrupts ?? []).map((i) => i.id).filter(Boolean) as string[];
      if (sc.status !== "interrupted" || !ids.length) return;
      const res = await app.callServerTool({ name: "get_thread", arguments: { thread_id: sc.thread_id } }).catch(() => null);
      const now = res?.structuredContent as ThreadView | undefined;
      if (!now?.thread_id) return;
      const pendingNow = new Set((now.interrupts ?? []).map((i) => i.id));
      const gone = ids.filter((id) => !pendingNow.has(id));
      if (gone.length) setAnswered((a) => [...a, ...gone]);
    };
  }, [onView]);

  // The agent's reply to a run the model didn't see finish: a run the card started (a click) or
  // one still going when its tool call returned. Shown in the card, since a card action never makes
  // the host model speak (MCP Apps: the model only answers user turns).
  const [reply, setReply] = React.useState("");

  /** A run the model didn't see finish has settled: show the agent's reply in the card and tell
   *  the model silently, so its next answer matches what happened instead of the stale state. */
  const settled = React.useCallback(async (v: ThreadView, outlivedCall = false) => {
    const text = lastReply(v);
    setReply(text);
    const pending = v.interrupts?.length ? v.interrupts.map((i) => questionOf(i.value)).join("; ") : "";
    const note = v.error
      ? `The agent run failed: ${v.error}`
      : pending
        ? `The agent paused and is waiting for the user in the card: ${pending}.`
        : (() => {
            const result = finalResult(v);
            return `The agent finished (thread ${v.thread_id}).${result ? ` ${result === text ? "Its reply" : "Its result"}: ${result}` : ""}`;
          })();
    // Hosts keep only the latest context update, so each one carries everything the user did in
    // this card. Without it the model sees only its first request and the agent's last reply (and
    // took a destination the user switched to in the card for a mistake).
    const did = actions.current.length ? ` What the user did in the card, in order: ${actions.current.join(" ")}` : "";
    await app.updateModelContext({ content: [{ type: "text", text: `Update from the ${v.graph_id ?? "agent"} card: ${note}${did}` }] }).catch(() => {});

    // A card action never starts a model turn. When the agent has handed control back (it replied
    // or finished, rather than pausing on another card), post a short message in the user's voice
    // so the host model takes its turn: it relays the agent's question or sums up. The details are
    // already in the model context above; hosts deliver it with the next user message, which this
    // is (MCP Apps: ui/update-model-context, then ui/message).
    // Also when a run outlived its tool call: the model already said "still running" and would
    // otherwise never hear that it finished.
    const action = lastAction.current ?? (outlivedCall ? "The agent has finished. What's the result?" : null);
    lastAction.current = null;
    if (!action || pending || !v.run_id || followedUp.current.has(v.run_id)) return;
    if (!app.getHostCapabilities()?.message) return;
    followedUp.current.add(v.run_id);
    await app.sendMessage({ role: "user", content: [{ type: "text", text: action }] }).catch(() => {});
  }, []);

  // What the user last did in the card, for the follow-up message; runs already followed up.
  const lastAction = React.useRef<string | null>(null);
  const followedUp = React.useRef(new Set<string>());
  const actions = React.useRef<string[]>([]);
  const onAction = React.useCallback((text: string) => {
    lastAction.current = text;
    actions.current.push(text);
  }, []);

  // A run the card started that finished within the tool call settles now; a slow one settles
  // when the poll below sees it finish.
  const onCardRun = React.useCallback((v: ThreadView) => {
    if (isBusy(v)) setReply("");
    else settled(v);
  }, [settled]);

  // Poll while the card's own run is still going (it outlasted the tool call's wait). It follows
  // that run by ID, so a newer run on the same thread can't take this card over. A failed request
  // is retried with backoff; after a few failures the card says so and offers a retry.
  const [pollFailures, setPollFailures] = React.useState(0);
  const viewRef = React.useRef(view);
  viewRef.current = view;
  const [pollTick, setPollTick] = React.useState(0);
  React.useEffect(() => {
    if (!view || !isBusy(view) || view.superseded || pollFailures >= 5) return;
    const t = setTimeout(async () => {
      try {
        const asked = view.run_id;
        const res = await app.callServerTool({ name: "get_thread", arguments: { thread_id: view.thread_id, ...(asked ? { run_id: asked } : {}) } });
        const sc = res.structuredContent as ThreadView | undefined;
        if (res.isError || !sc?.thread_id) throw new Error("no thread in the reply");
        if (viewRef.current?.run_id !== asked) return; // the card moved on while this was in flight
        if (sc.superseded) return onSuperseded();
        const next = { ...sc, graph_id: sc.graph_id ?? view.graph_id };
        setPollFailures(0);
        onView(next);
        if (!isBusy(next)) settled(next, true);
        else setPollTick((n) => n + 1); // same state: poll again
      } catch {
        setPollFailures((n) => n + 1);
      }
    }, pollFailures ? Math.min(1000 * 2 ** pollFailures, 10000) : 1000);
    return () => clearTimeout(t);
  }, [view, settled, pollFailures, pollTick, onView, onSuperseded]);

  if (!view) return <div className="gp-bar">Waiting for the agent…</div>;
  if (view.superseded)
    return (
      <div className="gp-bar">
        <span>{view.graph_id ?? "agent"}</span>
        <span>✓ This step is done.</span>
      </div>
    );
  const handlers: Handlers = { onView, onSuperseded, onCardRun, onAction, onError: setErr };
  const stream = makeStream(view, handlers);
  // UI pushed without a run_id (older servers) is always shown.
  const ui = ((view.values?.ui ?? []) as UIMessage[]).filter((m) => {
    const runId = m?.metadata?.run_id as string | undefined;
    return m?.type === "ui" && (!runId || ownRuns.includes(runId));
  });
  const all = view.status === "interrupted" ? view.interrupts ?? [] : [];
  const live = all.filter((i) => !(i.id && answered.includes(i.id)));
  const stale = all.length > 0 && live.length === 0;

  const decide = async (interrupt: Interrupt, action: string) => {
    setBusy(true);
    setErr(null);
    try {
      await makeStream(view, handlers, interrupt).submit(null, { command: { resume: { action } } }); // onCardRun reports the outcome
    } catch {
      // shown through onError
    } finally {
      setBusy(false);
    }
  };

  /** One pending pause: the agent's own component named by its `type`, otherwise its question,
   *  with buttons only when the pause offers actions. */
  const renderPause = (interrupt: Interrupt, index: number) => {
    const value = interrupt.value;
    const key = `interrupt-${interrupt.id ?? index}`;
    if (value && typeof value === "object" && typeof value.type === "string" && view.graph_id && hasComponent(view.graph_id, value.type)) {
      const message: UIMessage = { type: "ui", id: key, name: value.type, props: value };
      return <LoadExternalComponent key={key} stream={makeStream(view, handlers, interrupt) as any} message={message as any} namespace={view.graph_id} fallback={<div className="gp-bar">Loading {value.type}…</div>} />;
    }
    const actionsOffered = value && typeof value === "object" && Array.isArray(value.actions) ? (value.actions as string[]).filter((a) => a !== "edit") : [];
    return (
      <div key={key} className="gp-approval">
        <strong>{questionOf(value)}</strong>
        {value && typeof value === "object" && typeof value.summary === "string" && value.summary !== questionOf(value) && <span>{value.summary}</span>}
        {actionsOffered.length ? (
          <div>
            {actionsOffered.map((a) => (
              <button key={a} className={a === "approve" ? "gp-primary" : ""} disabled={busy} onClick={() => decide(interrupt, a)}>
                {a[0].toUpperCase() + a.slice(1)}
              </button>
            ))}
          </div>
        ) : (
          <span className="gp-muted">Answer in the conversation.</span>
        )}
      </div>
    );
  };

  return (
    <>
      <div className="gp-bar">
        <span>{view.graph_id ?? "agent"}</span>
        <span>{isBusy(view) ? `Working${view.next?.length ? `: ${view.next.join(", ")}` : ""}…` : view.status}</span>
      </div>
      {ui.map((m) => (
        <LoadExternalComponent key={m.id} stream={stream as any} message={m as any} namespace={view.graph_id} fallback={<div className="gp-bar">Loading {m.name}…</div>} />
      ))}
      {stale && <div className="gp-bar">✓ This step is done.</div>}
      {live.map(renderPause)}
      {reply && !isBusy(view) && <div className="gp-reply"><Markdownish text={reply} /></div>}
      {pollFailures >= 5 && (
        <div className="gp-err">
          Lost contact with the agent. <button onClick={() => setPollFailures(0)}>Retry</button>
        </div>
      )}
      {(err || view.error) && <div className="gp-err">{err ?? view.error}</div>}
    </>
  );
}

loadAgentBundles();
const root = createRoot(document.getElementById("root")!);
root.render(<AgentUI initial={null} />);
await app.connect();
const theme = (app.getHostContext() as { theme?: string } | undefined)?.theme;
if (theme) document.documentElement.dataset.theme = theme;
