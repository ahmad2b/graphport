"""Graphport conformance check: what ChatGPT and Claude rely on, over raw HTTP.

Checks, against a running server: handshakes (old and new MCP), the MCP Apps extension, tool
and resource metadata, every tool, errors, host/origin checks and compression. Then a full trip
with the example travel planner.

    uv run python tests/conformance.py http://localhost:2024 travel
"""

from __future__ import annotations

import gzip
import json
import sys
from typing import Any

import httpx

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:2024"
SCENARIO = sys.argv[2] if len(sys.argv) > 2 else "travel"
URL = f"{BASE}/graphport/mcp"
UI = "io.modelcontextprotocol/ui"
CARD = "ui://graphport/agent-ui-v2.html"
MIME = "text/html;profile=mcp-app"
MODERN = "2026-07-28"
TOOLS = {"list_agents", "list_threads", "get_thread", "get_thread_history", "start_run", "resume_run", "list_runs", "cancel_run", "screen_action"}
UI_TOOLS = {"get_thread", "start_run", "resume_run"}

http = httpx.Client(timeout=120)
results: list[tuple[str, str, str]] = []  # (status, name, detail)


def check(name: str, ok: bool, detail: str = "", *, warn: bool = False) -> bool:
    results.append(("PASS" if ok else ("WARN" if warn else "FAIL"), name, detail))
    print(f"{results[-1][0]:4}  {name}{f'  ({detail})' if detail else ''}")
    return ok


def rpc(method: str, params: dict[str, Any] | None = None, *, modern: bool = True, headers: dict[str, str] | None = None) -> httpx.Response:
    params = dict(params or {})
    h = {"content-type": "application/json", "accept": "application/json, text/event-stream", **(headers or {})}
    if modern:
        params["_meta"] = {
            **params.get("_meta", {}),
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientInfo": {"name": "graphport-conformance", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {"extensions": {UI: {"mimeTypes": [MIME]}}},
        }
        h |= {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
        if method == "tools/call":
            h["Mcp-Name"] = params["name"]
        elif method == "resources/read":
            h["Mcp-Name"] = params["uri"]
    return http.post(URL, headers=h, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def body(r: httpx.Response) -> dict[str, Any]:
    text = r.text
    if text.startswith("event:"):  # SSE framing (old-protocol clients)
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


def result(method: str, params: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    out = body(rpc(method, params, **kw))
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return result("tools/call", {"name": name, "arguments": args})


def view(name: str, args: dict[str, Any]) -> dict[str, Any]:
    r = tool(name, args)
    if r.get("isError"):
        raise RuntimeError(f"{name}: {r['content'][0]['text'][:300]}")
    return r["structuredContent"]


def pending(v: dict[str, Any]) -> dict[str, Any] | None:
    return v["interrupts"][0]["value"] if v.get("interrupts") else None


# ---- 1. Handshakes and the MCP Apps extension ------------------------------------------------
legacy = result(
    "initialize",
    {"protocolVersion": "2025-11-25", "capabilities": {"extensions": {UI: {"mimeTypes": [MIME]}}}, "clientInfo": {"name": "c", "version": "1"}},
    modern=False,
)
check("old handshake (initialize, 2025-11-25)", legacy.get("protocolVersion") == "2025-11-25", legacy.get("protocolVersion"))
# The 2025-11-25 schema has no server `extensions` field and the MCP Apps spec doesn't require
# the server to declare it, so the Python MCP SDK omits it there.
check("  declares the MCP Apps extension", UI in (legacy["capabilities"].get("extensions") or {}), "not part of the 2025-11-25 schema", warn=True)
discover = result("server/discover")
check("new handshake (server/discover, 2026-07-28)", MODERN in discover.get("supportedVersions", []))
check("  declares the MCP Apps extension", UI in (discover["capabilities"].get("extensions") or {}))
check("  has instructions for the model", bool(discover.get("instructions")))

# ---- 2. Tools and the card resource ---------------------------------------------------------
tools = {t["name"]: t for t in result("tools/list")["tools"]}
check("tools/list has all 9 tools", TOOLS <= set(tools), ", ".join(sorted(TOOLS - set(tools))) or f"{len(tools)} tools")
for name in sorted(UI_TOOLS):
    meta = tools.get(name, {}).get("_meta") or {}
    check(f"  {name} links the card (_meta.ui.resourceUri + openai/outputTemplate)", meta.get("ui", {}).get("resourceUri") == CARD == meta.get("openai/outputTemplate"))
check("  other tools don't open a card", not any((tools[n].get("_meta") or {}).get("ui") for n in TOOLS - UI_TOOLS - {"screen_action"} if n in tools))
check("  screen_action is for the card only (_meta.ui.visibility = [\"app\"])", (tools.get("screen_action", {}).get("_meta") or {}).get("ui", {}).get("visibility") == ["app"])
check("  start_run takes messages only (no `command`)", "command" not in tools.get("start_run", {}).get("inputSchema", {}).get("properties", {}))
check("  start_run requires `agent`", "agent" in tools.get("start_run", {}).get("inputSchema", {}).get("required", []))

listed = next((r for r in result("resources/list")["resources"] if r["uri"] == CARD), None)
check("resources/list has the card", listed is not None and listed.get("mimeType") == MIME, listed and listed.get("mimeType"))
read = rpc("resources/read", {"uri": CARD}, headers={"accept-encoding": "gzip"})
content = body(read)["result"]["contents"][0]
html = content.get("text", "")
check("resources/read returns the card", content.get("mimeType") == MIME and html.lower().startswith("<!doctype html"), f"{len(html) / 1e6:.1f} MB")
check("  with the agent's UI bundle inlined", "data-lgui-graph=" in html)
csp_list = ((listed or {}).get("_meta") or {}).get("ui", {}).get("csp")
csp_item = (content.get("_meta") or {}).get("ui", {}).get("csp")
check("  allowed domains on the listing (_meta.ui.csp)", csp_list is not None, json.dumps(csp_list) if csp_list else "none declared", warn=True)
check("  allowed domains on the content item too", csp_item is not None or csp_list is None, "listing only" if csp_item is None else "", warn=True)
check("  compressed for clients that accept gzip", read.headers.get("content-encoding") == "gzip", read.headers.get("content-encoding") or "not compressed", warn=True)

# ---- 3. Security checks ------------------------------------------------------------------------
bad_host = http.post(URL, headers={"host": "evil.example", "content-type": "application/json", "accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
check("unknown Host header refused", bad_host.status_code in (400, 403, 421), str(bad_host.status_code))
bad_origin = rpc("tools/list", headers={"origin": "https://evil.example"})
check("unknown Origin refused", bad_origin.status_code == 403, str(bad_origin.status_code))
good_origin = rpc("tools/list", headers={"origin": "https://chatgpt.com"})
check("chatgpt.com Origin allowed", good_origin.status_code == 200, str(good_origin.status_code))

# ---- 4. Errors come back as tool errors, not crashes --------------------------------------------
bad_agent = tool("start_run", {"agent": "no-such-agent", "input": {}})
check("unknown agent -> tool error", bool(bad_agent.get("isError")), bad_agent["content"][0]["text"][:80])
bad_thread = tool("get_thread", {"thread_id": "00000000-0000-0000-0000-000000000000"})
check("unknown thread -> tool error", bool(bad_thread.get("isError")), bad_thread["content"][0]["text"][:80])

# ---- 5. The agent, end to end -----------------------------------------------------------------
agents = view("list_agents", {})["agents"]
check("list_agents finds the agent", any(a["graph_id"] == "agent" for a in agents), ", ".join(a["graph_id"] for a in agents))
schema = next((a.get("input_schema") or {} for a in agents if a["graph_id"] == "agent"), {})
check("  with its input schema (so the model knows what to send)", bool(schema.get("fields")), ", ".join(schema.get("fields", {})) or "no fields")
broken = tool("start_run", {"agent": "agent", "input": {"messages": [{"role": "nobody", "content": "x"}]}})
reason = broken["content"][0]["text"] if broken.get("isError") else (broken.get("structuredContent") or {}).get("error") or ""
check("a failed run reports why, not just that it failed", len(reason) > 40 and "Error executing tool start_run" != reason.strip(), reason[:90])


def say(text: str, thread_id: str | None = None) -> dict[str, Any]:
    return view("start_run", {"agent": "agent", "input": {"messages": [{"role": "user", "content": text}]}, **({"thread_id": thread_id} if thread_id else {})})


def ui_names(v: dict[str, Any]) -> list[str]:
    return [u["name"] for u in v["values"].get("ui", []) if u.get("metadata", {}).get("run_id") == v["run_id"]]


def travel() -> str:
    """The trip, card by card. Stops at the first step that fails and says why (often the agent's
    model: a missing API key, or the model replying with text instead of opening the next card)."""
    v = say("Plan a trip to Porto from May 10 to May 15, 2027")
    p = pending(v)
    if not check("start_run waits and returns the pause", v["status"] == "interrupted" and v["run_status"] == "success" and p and p["type"] == "destination",
                 v.get("error") or f"{v['status']}, {p and p['type']}"):
        return v["thread_id"]
    thread = v["thread_id"]
    v = view("screen_action", {"agent": "agent", "thread_id": thread, "command": {"resume": {"query": "Lisbon"}}})
    p = pending(v)
    if not check("card search again (screen_action + command.resume)", bool(p) and p["type"] == "destination" and "Lisbon" in p["candidates"][0]["label"],
                 v.get("error") or (p and p["candidates"][0]["label"])):
        return thread
    v = view("screen_action", {"agent": "agent", "thread_id": thread, "command": {"resume": p["candidates"][0]}})
    p = pending(v)
    if p and p["type"] == "dates":  # the model may confirm the dates in the calendar card first
        check("  agent paused on the calendar card", True, "dates were in the message; the model asked anyway", warn=True)
        v = view("screen_action", {"agent": "agent", "thread_id": thread, "command": {"resume": {"start_date": "2027-05-10", "end_date": "2027-05-15"}}})
        p = pending(v)
    msgs = v["values"].get("messages", [])
    ended = str(msgs[-1].get("content"))[:70] if msgs else ""
    if not check("card pick (command.resume) -> next pause", bool(p) and p["type"] == "activities" and len(p.get("options", [])) > 0,
                 f"{p['type']}, {len(p.get('options', []))} options" if p else v.get("error") or f"the agent's model stopped with text: {ended!r}"):
        return thread
    v = view("resume_run", {"thread_id": thread, "agent": "agent", "resume": {"selected": [o["title"] for o in p["options"][:2]]}})
    if check("resume_run (model answers a pause)", v["status"] == "idle" and "trip" in ui_names(v), v.get("error") or f"{v['status']}, ui {ui_names(v)}"):
        trip = v["values"]["ui"][-1]["props"]
        check("  trip uses the place picked in the card", trip["destination"].startswith("Lisbon") and trip["start_date"] == "2027-05-10", f"{trip['destination']}, {trip['start_date']}")
    return thread


if SCENARIO != "travel":
    sys.exit(f"unknown scenario {SCENARIO}")
thread = travel()
v = view("get_thread", {"thread_id": thread})

hist = view("get_thread_history", {"thread_id": thread, "limit": 5})
check("get_thread_history returns checkpoints", len(hist["checkpoints"]) > 0, f"{len(hist['checkpoints'])}")
runs = view("list_runs", {"thread_id": thread})["runs"]
check("list_runs lists the thread's runs, newest first", len(runs) >= 1 and runs[0]["created_at"] >= runs[-1]["created_at"], f"{len(runs)} runs")
threads = view("list_threads", {"limit": 20})["threads"]
check("list_threads includes the thread", any(t["thread_id"] == thread for t in threads))
again = view("get_thread", {"thread_id": thread})
check("get_thread in a new call sees the same state", again["thread_id"] == thread and again["status"] == v["status"])

# cancel_run: start a run through LangGraph's own API (start_run would wait for it) and cancel it.
fresh = http.post(f"{BASE}/threads", json={}).json()["thread_id"]
run = http.post(f"{BASE}/threads/{fresh}/runs", json={"assistant_id": "agent", "input": {"messages": [{"role": "user", "content": "Plan a trip to Rome"}]}}).json()
cancelled = tool("cancel_run", {"thread_id": fresh, "run_id": run["run_id"]})
status = (cancelled.get("structuredContent") or {}).get("run_status")
if status == "success":  # the run finished before the cancel arrived: nothing was proven
    check("cancel_run stops a running run and reports it", False, "the run finished before the cancel; inconclusive", warn=True)
else:
    check("cancel_run stops a running run and reports it", not cancelled.get("isError") and status in ("interrupted", "error"), f"run status {status}")

fails = [r for r in results if r[0] == "FAIL"]
warns = [r for r in results if r[0] == "WARN"]
print(f"\n{len(results) - len(fails) - len(warns)} passed, {len(warns)} warnings, {len(fails)} failed")
sys.exit(1 if fails else 0)
