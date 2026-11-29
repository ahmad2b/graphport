"""Graphport plugin: expose this LangGraph server's threads and runs as an MCP server.

Install it into the LangGraph server's environment, then add one line to langgraph.json:

    "http": {"app": "graphport:app"}

It serves MCP at /graphport/mcp (the server's own one-shot MCP stays at /mcp), calls the server's
own API in-process (`get_client(url=None)`), and renders the agent's own LangGraph UI (ui.tsx)
inside ChatGPT / Claude as an MCP App. No auth yet.
"""

from __future__ import annotations

import asyncio
import functools
import os
from typing import Any

from langgraph_sdk import get_client
from mcp.types import ToolAnnotations

# Graphport runs inside the LangGraph server, on that server's MCP SDK: 2.0 or newer (LangGraph
# server 0.18+ already has it). On an older server, say what to update instead of a bare ImportError.
try:
    from mcp.server.apps import Apps
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError as e:
    raise ImportError(
        "Graphport needs MCP SDK 2.0 or newer, which LangGraph server 0.18+ includes. "
        "Update the server, e.g. `pip install -U langgraph-api` (or redeploy on a current image)."
    ) from e

_NAME = "graphport"
# How to work with a LangGraph agent, for ChatGPT and Claude: they don't know LangGraph's threads,
# runs or interrupts. From LangGraph's docs (threads hold a conversation's state; one run per thread
# at a time; an interrupt waits until resumed) and from testing Graphport in ChatGPT.
_INSTRUCTIONS = (
    "These tools connect you to LangGraph agents. An agent does one job; a thread is one "
    "conversation with an agent and keeps its history; a run is one turn of the agent on a thread.\n"
    "1. One conversation here is one thread. The first start_run creates it (no thread_id); after "
    "that, always pass the same thread_id. Start a new thread only when the person asks to start "
    "over or wants something unrelated to what the agent is doing.\n"
    "2. Use list_agents to pick the agent (if there's only one, use it). Send the person's words "
    "unchanged, as {\"messages\": [{\"role\": \"user\", \"content\": ...}]} unless the agent's "
    "input_schema asks for other fields. Don't rephrase or add instructions.\n"
    "3. start_run waits for the agent. If the result says it's still running, don't start another "
    "run on that thread: one run per thread at a time. Its screen keeps updating; use get_thread "
    "later if the person asks.\n"
    "4. When a result's status is interrupted, the agent is waiting for the person. If its screen "
    "shows the question, tell them to answer there. If they answer in the conversation, pass their "
    "answer with resume_run. Never answer for them, and don't guess an answer they didn't give.\n"
    "5. A message that reports a choice made on the agent's screen (\"I picked ...\") has already "
    "reached the agent: don't send it again. Reply from the screen's update (relay the agent's "
    "question, or sum up the result).\n"
    "6. If a tool fails, tell the person what went wrong in plain words; don't retry the same call "
    "blindly."
)


def _transport_security():
    """Keep the SDK's DNS-rebinding protection on, but let the public hostname through.
    Without this, the SDK accepts only localhost Host headers and any deployed or tunneled
    server answers 421 Misdirected Request. GRAPHPORT_ALLOWED_HOSTS: comma list of exact
    hostnames as they appear in the Host header, e.g. "agent.example.com"."""
    from mcp.server.transport_security import TransportSecuritySettings

    split = lambda v: [s.strip() for s in v.split(",") if s.strip()]  # noqa: E731
    local = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=local + split(os.environ.get("GRAPHPORT_ALLOWED_HOSTS", "")),
        allowed_origins=[f"http://{h}" for h in local]
        + split(os.environ.get("GRAPHPORT_ALLOWED_ORIGINS", "https://claude.ai,https://chatgpt.com")),
    )


# Stateless JSON over Streamable HTTP, at its own path (the server's built-in MCP stays at /mcp).
# The MCP Apps extension is declared in the handshake: hosts render cards only for servers that
# support it (the SDK's `Apps` helper declares it).
mcp = MCPServer(_NAME, instructions=_INSTRUCTIONS, extensions=[Apps()])


def _make_app():
    return mcp.streamable_http_app(
        streamable_http_path="/graphport/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=_transport_security(),
    )


READ = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)

# ---- MCP App: the agent's own LangGraph UI (ui.tsx components) rendered inside ChatGPT/Claude.
AGENT_UI_URI = "ui://graphport/agent-ui-v2.html"
MCP_APP_MIME = "text/html;profile=mcp-app"
# Tools whose results the host should render with the agent UI (MCP Apps + ChatGPT's key).
UI_META = {"ui": {"resourceUri": AGENT_UI_URI}, "openai/outputTemplate": AGENT_UI_URI}
# A tool only the agent's screen may call: hosts must not list it to the model (MCP Apps
# visibility ["app"]), so answers sent through it come from the screen, not from the model.
SCREEN_ONLY_META = {"ui": {"resourceUri": AGENT_UI_URI, "visibility": ["app"]}, "openai/widgetAccessible": True}


def _agent_ui_bundles() -> str:
    """Each graph's UI bundle as built by LangGraph's own bundler (langgraph.json "ui"),
    inlined as inert text. The widget runs them once React is ready. Inlined because the
    host's iframe can't load /ui/<graph>/entrypoint.js from this server."""
    import json
    from pathlib import Path

    try:
        from langgraph_api.js.ui import UI_PUBLIC_DIR, UI_SCHEMAS_FILE
    except ImportError:
        return ""
    if not Path(UI_SCHEMAS_FILE).exists():
        return ""
    out = []
    for graph, schema in json.loads(Path(UI_SCHEMAS_FILE).read_text()).items():
        for asset in schema.get("assets", []):
            text = (Path(UI_PUBLIC_DIR) / graph / Path(asset).name).read_text()
            # A JSON string with "<" escaped: the HTML parser can never see "</script" or "<!--"
            # inside it (both occur in real bundles and would swallow the rest of the page).
            data = json.dumps(text).replace("<", "\\u003c")
            kind = "data-lgui-css" if asset.endswith(".css") else "data-lgui-graph"
            out.append(f'<script type="application/json" {kind}="{graph}">{data}</script>')
    return "\n".join(out)


def _card_meta() -> dict[str, Any]:
    """The card's `_meta`. The card can't reach other sites unless the server declares them (MCP
    Apps CSP), so an agent whose UI loads map tiles or photos, or calls an API from the browser,
    lists those origins in GRAPHPORT_RESOURCE_DOMAINS (images, scripts, styles, fonts) and
    GRAPHPORT_CONNECT_DOMAINS (fetch / WebSocket), comma-separated."""
    split = lambda v: [x.strip() for x in (v or "").split(",") if x.strip()]  # noqa: E731
    resource = split(os.environ.get("GRAPHPORT_RESOURCE_DOMAINS"))
    connect = split(os.environ.get("GRAPHPORT_CONNECT_DOMAINS"))
    ui: dict[str, Any] = {"prefersBorder": False}
    meta: dict[str, Any] = {"ui": ui}
    if resource or connect:
        ui["csp"] = {"resourceDomains": resource, "connectDomains": connect}
        meta["openai/widgetCSP"] = {"resource_domains": resource, "connect_domains": connect}  # ChatGPT's own key
    return meta


@mcp.resource(AGENT_UI_URI, mime_type=MCP_APP_MIME, meta=_card_meta())
def agent_ui() -> str:
    """The MCP App HTML: React + LangGraph's LoadExternalComponent, plus this server's UI bundles."""
    from pathlib import Path

    html = (Path(__file__).parent / "static" / "agent-ui.html").read_text()
    # A unique marker, not "</head>": that string also occurs inside the inlined widget JS.
    import re

    bundles = _agent_ui_bundles()
    return re.sub(r'<meta name="graphport-agent-bundles"[^>]*>', lambda _m: bundles, html, count=1)


_client = None


def lg():
    """In-process client for this same server (no URL = ASGI transport, no network)."""
    global _client
    if _client is None:
        _client = get_client(url=None)
    return _client


# How long a tool call waits for its run before returning "still running" (the card then polls).
# Hosts time tool calls out at about a minute, so stay well under it.
RUN_WAIT_S = float(os.environ.get("GRAPHPORT_RUN_WAIT_MS", "25000")) / 1000


async def _wait_for_run(thread_id: str, run: dict[str, Any]) -> dict[str, Any]:
    """Wait (bounded) for a run to finish, so the model answers with the result instead of
    "processing". Returns the run as it stands afterwards."""
    try:
        await asyncio.wait_for(lg().runs.join(thread_id, run["run_id"]), RUN_WAIT_S)
    except Exception:  # timed out or failed: the refreshed run reports its real status
        pass
    return await lg().runs.get(thread_id, run["run_id"])


async def _thread_view(thread_id: str, run: dict[str, Any] | None = None) -> dict[str, Any]:
    """GET /threads/{id} + /state (+ a run: the given one, else the latest), flattened to what a
    chat client needs."""
    thread = await lg().threads.get(thread_id)
    state = await lg().threads.get_state(thread_id)
    asked_for = run["run_id"] if run else None
    if run is None:
        latest = await lg().runs.list(thread_id, limit=1)
        run = latest[0] if latest else None
    else:  # just created: report its current status, not the create-time snapshot
        run = await lg().runs.get(thread_id, run["run_id"])
    interrupts = [i for t in state.get("tasks", []) for i in t.get("interrupts", [])]
    view = {
        "thread_id": thread_id,
        "graph_id": (thread.get("metadata") or {}).get("graph_id"),  # which UI bundle renders it
        "status": thread.get("status"),  # idle | busy | interrupted | error
        "run_id": run["run_id"] if run else None,
        # The assistant that ran it: continue with the same one (assistants on one graph can differ
        # in configuration), while graph_id picks the UI bundle.
        "assistant_id": run.get("assistant_id") if run else None,
        "run_status": run["status"] if run else None,  # pending | running | success | error | ...
        "values": state.get("values"),
        "next": state.get("next"),  # the step(s) that run next: live progress for the card
        "interrupts": interrupts,
        "updated_at": thread.get("updated_at"),
    }
    if asked_for:
        # The state is always the thread's latest. If a newer run has started since, this run's
        # screen is out of date: say so, so it doesn't show the newer run's question as its own.
        latest = await lg().runs.list(thread_id, limit=1)
        if latest and latest[0]["run_id"] != asked_for:
            # Nothing else: the thread's state now belongs to the newer run.
            return {"thread_id": thread_id, "run_id": asked_for, "run_status": view["run_status"], "superseded": True}
    if run and run["status"] == "error":
        # Joining a finished run returns its outcome at once: {"__error__": {error, message}}.
        out = await lg().runs.join(thread_id, run["run_id"])
        err = out.get("__error__") if isinstance(out, dict) else None
        view["error"] = f"{err.get('error')}: {err.get('message')}" if isinstance(err, dict) else "The agent run failed."
    return view


async def _tool_responses_for_dangling_calls(thread_id: str) -> list[dict[str, Any]]:
    """Generative-UI agents often answer a tool call with a UI card instead of a tool message. Model
    APIs reject the next turn in that state, so LangGraph's Agent Chat UI adds a hidden tool reply per
    dangling call before each new user message (ensureToolCallsHaveResponses). Same here."""
    import uuid

    state = await lg().threads.get_state(thread_id)
    messages = (state.get("values") or {}).get("messages") or []
    # Per call: a message with two tool calls and one reply still has one call to answer.
    answered = {m.get("tool_call_id") for m in messages if isinstance(m, dict) and m.get("type") == "tool"}
    out: list[dict[str, Any]] = []
    for m in messages:
        if not isinstance(m, dict) or m.get("type") != "ai":
            continue
        for tc in m.get("tool_calls") or []:
            if tc.get("id") and tc["id"] not in answered:
                out.append({"type": "tool", "tool_call_id": tc["id"], "id": f"do-not-render-{uuid.uuid4()}",
                            "name": tc.get("name"), "content": "Successfully handled tool call."})
    return out


async def _pending(thread_id: str) -> list[dict[str, Any]]:
    state = await lg().threads.get_state(thread_id)
    return [i for t in state.get("tasks", []) for i in t.get("interrupts", [])]


def _screen_only(interrupt: dict[str, Any]) -> bool:
    """A question the agent marked to be answered on its screen only ({"answer_on": "screen"})."""
    value = interrupt.get("value")
    return isinstance(value, dict) and value.get("answer_on") == "screen"


async def _check_answer_targets(thread_id: str, resume: Any) -> None:
    """An answer addressed by question ID ({"<interrupt id>": value}, as the screen sends) must
    target questions that are still open; otherwise it would land on a question that was already
    answered (an old screen, a double click)."""
    if not (isinstance(resume, dict) and resume and all(isinstance(k, str) and len(k) == 32 for k in resume)):
        return
    open_ids = {i.get("id") for i in await _pending(thread_id)}
    if not set(resume) <= open_ids:
        raise ToolError("That question was already answered or is no longer open. Get the thread to see where it stands.")


def _question(value: Any) -> str:
    """A pause's question in a few words, for messages to the model."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("title", "question", "summary", "data", "message", "prompt"):
            if isinstance(value.get(key), str):
                return value[key]
        if isinstance(value.get("type"), str):
            return f'the "{value["type"]}" step'
    return "a decision"


def _describe(e: Exception) -> str:
    """What went wrong, in words the model can act on (e.g. the server's 404 body)."""
    response = getattr(e, "response", None)
    request = getattr(e, "request", None)
    if response is not None and request is not None:
        return f"{request.method} {request.url.path} -> {response.status_code}: {response.text[:300]}"
    return str(e) or type(e).__name__


def _tool(**kwargs: Any):
    """mcp.tool, but a failure reaches the model with its reason. The SDK shows only
    "Error executing tool <name>" for any exception other than ToolError."""

    def decorate(fn):
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kw: Any):
            try:
                return await fn(*args, **kw)
            except ToolError:
                raise
            except Exception as e:
                raise ToolError(f"Graphport: {_describe(e)}") from e

        return mcp.tool(**kwargs)(wrapper)

    return decorate


@_tool(annotations=READ)
async def list_agents() -> dict[str, Any]:
    """List the agents this server runs, each with the exact `input_schema` start_run's `input`
    must follow. Call this before start_run.  [POST /assistants/search, GET /assistants/{id}/schemas]"""
    rows = await lg().assistants.search(limit=50)
    agents = []
    for a in rows:
        try:
            schema = (await lg().assistants.get_schemas(a["assistant_id"])).get("input_schema") or {}
        except Exception:  # a graph whose schema can't be generated still gets listed
            schema = {}
        agents.append({
            "assistant_id": a["assistant_id"],
            "graph_id": a["graph_id"],
            "name": a.get("name"),
            "description": a.get("description"),
            "input_schema": _compact_schema(schema),
        })
    return {"agents": agents}


def _compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Field names, types and descriptions only: enough for a model to build valid input."""
    props = schema.get("properties") or {}
    return {
        "fields": {k: {kk: v[kk] for kk in ("type", "description", "enum") if kk in v} for k, v in props.items()},
        "required": schema.get("required", []),
    }


@_tool(annotations=READ)
async def list_threads(limit: int = 10) -> dict[str, Any]:
    """Recent conversation threads, newest first.  [POST /threads/search]"""
    rows = await lg().threads.search(limit=limit, sort_by="updated_at", sort_order="desc")
    return {"threads": [{"thread_id": t["thread_id"], "status": t["status"], "updated_at": t["updated_at"], "metadata": t.get("metadata")} for t in rows]}


@_tool(annotations=READ, meta=UI_META)
async def get_thread(thread_id: str, run_id: str | None = None) -> dict[str, Any]:
    """Where a thread stands: status, current values, pending interrupts. Pass run_id to follow one
    run (the screen does this) rather than whichever run is newest.
    [GET /threads/{id}, GET /threads/{id}/state, GET /threads/{id}/runs/{run_id}]"""
    return await _thread_view(thread_id, {"run_id": run_id} if run_id else None)


@_tool(annotations=READ)
async def get_thread_history(thread_id: str, limit: int = 10) -> dict[str, Any]:
    """Past checkpoints of a thread, newest first.  [POST /threads/{id}/history]"""
    rows = await lg().threads.get_history(thread_id, limit=limit)
    return {"checkpoints": [{"checkpoint_id": h["checkpoint"]["checkpoint_id"], "next": h.get("next"), "created_at": h.get("created_at"), "values": h.get("values")} for h in rows]}


async def _send(agent: str, input: dict[str, Any] | None, thread_id: str | None, command: dict[str, Any] | None) -> dict[str, Any]:
    """Start a run with a message (input) or a LangGraph command, and wait for it (bounded)."""
    existing = thread_id is not None
    if thread_id is None:
        thread_id = (await lg().threads.create(metadata={"source": "graphport-mcp"}))["thread_id"]
    if command:  # a LangGraph Command ({update, goto, resume}), as the agent's UI components send
        if "resume" in command:
            await _check_answer_targets(thread_id, command["resume"])
        run = await lg().runs.create(thread_id, agent, command=command, multitask_strategy="reject")
    else:
        if existing and (await lg().threads.get(thread_id)).get("status") == "interrupted":
            # A new message would leave the agent's question unanswered (its tool is still paused),
            # and pretending the tool finished would mislead the agent. Say what's pending instead.
            pending = await _pending(thread_id)
            asks = "; ".join(_question(i.get("value")) for i in pending) or "a decision"
            if pending and all(_screen_only(i) for i in pending):
                raise ToolError(f"The agent is waiting for the person to answer on its screen: {asks}. Ask them to use the screen.")
            raise ToolError(
                f"The agent is waiting for an answer to: {asks}. If the person's message answers it, "
                f"call resume_run with this thread_id and their answer; their screen may also be "
                f"waiting for it."
            )
        if existing and isinstance((input or {}).get("messages"), list):
            # Skip calls the incoming messages already answer (a client may send its own tool reply).
            answered = {m.get("tool_call_id") for m in input["messages"] if isinstance(m, dict) and m.get("tool_call_id")}
            filler = [t for t in await _tool_responses_for_dangling_calls(thread_id) if t["tool_call_id"] not in answered]
            input = {**input, "messages": [*filler, *input["messages"]]}
        run = await lg().runs.create(thread_id, agent, input=input or {}, multitask_strategy="reject")
    return await _thread_view(thread_id, await _wait_for_run(thread_id, run))


@_tool(annotations=WRITE, meta=UI_META)
async def start_run(agent: str, input: dict[str, Any] | None = None, thread_id: str | None = None) -> dict[str, Any]:
    """Send the person's message to an agent on a thread (new thread if none) and wait for it to
    finish (up to ~25 s; if it's still running, the result says so and the screen keeps updating, so
    don't poll get_thread). `agent` is a graph_id or assistant_id from list_agents; `input` uses the
    field names in that agent's `input_schema`; if it has no fields, send the standard chat shape
    {"messages": [{"role": "user", "content": "..."}]}. Put the person's message in `content`
    exactly as they wrote it: don't rephrase, summarize or add instructions.
    To answer a question the agent is waiting on, use resume_run.
    [POST /threads, POST /threads/{id}/runs, GET .../join]"""
    return await _send(agent, input, thread_id, None)


@_tool(annotations=WRITE, meta=SCREEN_ONLY_META)
async def screen_action(thread_id: str, agent: str, input: dict[str, Any] | None = None, command: dict[str, Any] | None = None) -> dict[str, Any]:
    """For the agent's screen only: what the person did on it (an answer to the agent's question,
    or a LangGraph command a component sends). Hidden from the model."""
    return await _send(agent, input, thread_id, command)


@_tool(annotations=WRITE, meta=UI_META)
async def resume_run(thread_id: str, agent: str, resume: Any, interrupt_id: str | None = None) -> dict[str, Any]:
    """Answer the agent's pending question with what the person said, then wait for the agent
    (like start_run). Pass interrupt_id (from the thread's interrupts) when several are pending.
    Questions marked to be answered on the agent's screen are refused here.
    [POST /threads/{id}/runs with command.resume]"""
    pending = await _pending(thread_id)
    if not pending:
        raise ToolError("The agent isn't waiting for an answer on this thread.")
    if not interrupt_id and len(pending) > 1:
        listed = "; ".join(f"{i.get('id')}: {_question(i.get('value'))}" for i in pending)
        raise ToolError(f"Several questions are open; pass interrupt_id for the one the person answered. Open questions: {listed}")
    target = next((i for i in pending if i.get("id") == interrupt_id), None) if interrupt_id else pending[0]
    if target is None:
        raise ToolError("That question was already answered or is no longer open.")
    if _screen_only(target):
        raise ToolError(f"This question is answered on the agent's screen: {_question(target.get('value'))}. Ask the person to use the screen.")
    if interrupt_id or len(pending) > 1:
        resume = {target["id"]: resume}
    run = await lg().runs.create(thread_id, agent, command={"resume": resume}, multitask_strategy="reject")
    return await _thread_view(thread_id, await _wait_for_run(thread_id, run))


@_tool(annotations=READ)
async def list_runs(thread_id: str, limit: int = 10) -> dict[str, Any]:
    """Runs on a thread, newest first.  [GET /threads/{id}/runs]"""
    rows = await lg().runs.list(thread_id, limit=limit)
    return {"runs": [{"run_id": r["run_id"], "status": r["status"], "created_at": r["created_at"]} for r in rows]}


@_tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
async def cancel_run(thread_id: str, run_id: str) -> dict[str, Any]:
    """Stop a running run and return where the thread stands once it has stopped.
    [POST /threads/{id}/runs/{run_id}/cancel?wait=true]"""
    # Cancelling is asynchronous: wait (bounded) so the result reports the real outcome.
    try:
        await asyncio.wait_for(lg().runs.cancel(thread_id, run_id, wait=True), 10)
    except asyncio.TimeoutError:
        pass
    return await _thread_view(thread_id, {"run_id": run_id})


def _log_requests(inner):
    """Debug only (GRAPHPORT_LOG_REQUESTS=1): print what each MCP client sends, e.g. which
    protocol version and capabilities (elicitation? MCP Apps?) ChatGPT or Claude advertise."""
    import json
    import sys

    if os.environ.get("GRAPHPORT_LOG_REQUESTS") != "1":
        return inner

    async def wrapped(scope, receive, send):
        if scope["type"] != "http":
            return await inner(scope, receive, send)
        chunks, more = [], True
        while more:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            more = msg.get("more_body", False)
        body = b"".join(chunks)
        h = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        try:
            rpc = json.loads(body) if body else {}
        except ValueError:
            rpc = {"unparsed": body[:200].decode(errors="replace")}
        params = rpc.get("params", {}) if isinstance(rpc, dict) else {}
        meta = params.get("_meta", {}) if isinstance(params, dict) else {}
        entry = {
            "http": f"{scope['method']} {scope['path']}",
            "user_agent": h.get("user-agent"),
            "mcp_protocol_version_header": h.get("mcp-protocol-version"),
            "rpc_method": rpc.get("method") if isinstance(rpc, dict) else None,
            "initialize": {k: params.get(k) for k in ("protocolVersion", "capabilities", "clientInfo")} if isinstance(rpc, dict) and rpc.get("method") == "initialize" else None,
            "meta_protocol_version": meta.get("io.modelcontextprotocol/protocolVersion"),
            "meta_client_capabilities": meta.get("io.modelcontextprotocol/clientCapabilities"),
            "meta_client_info": meta.get("io.modelcontextprotocol/clientInfo"),
            "tool": params.get("name") if isinstance(params, dict) else None,
            "arguments": json.dumps(params.get("arguments"))[:500] if isinstance(params, dict) and params.get("arguments") else None,
        }
        print("GRAPHPORT_REQ " + json.dumps({k: v for k, v in entry.items() if v}), file=sys.stderr, flush=True)
        replay = [{"type": "http.request", "body": body, "more_body": False}]

        async def again():
            return replay.pop(0) if replay else await receive()

        return await inner(scope, again, send)

    return wrapped


# The Starlette app LangGraph mounts (its lifespan starts the MCP session manager).
app = _make_app()

# Compress JSON replies for clients that accept gzip: the card (with the agent's UI bundle) is
# megabytes of text. Starlette leaves event streams uncompressed.
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

for _r in app.router.routes:
    if getattr(_r, "path", None) == "/graphport/mcp":
        _r.app = GZipMiddleware(_r.app, minimum_size=1024)

if os.environ.get("GRAPHPORT_LOG_REQUESTS") == "1":
    # Keep the Starlette app (and its lifespan) intact; wrap only the MCP endpoint.
    for _r in app.router.routes:
        if getattr(_r, "path", None) == "/graphport/mcp":
            _r.app = _log_requests(_r.app)
