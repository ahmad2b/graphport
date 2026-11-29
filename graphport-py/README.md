# graphport-py

Graphport for **Python Agent Servers**. It runs inside your LangGraph Agent Server and turns your
agent into an MCP App, so people use it inside ChatGPT and Claude with its generative UI and
interrupts. See the [project README](../README.md) for what it is and why.

Graphport isn't published anywhere yet: you run it from this repository.

## Requirements

- **A Python Agent Server 0.18 or newer** (`langgraph-api`). On an older one, Graphport stops at
  startup and says what to update.
- **Python 3.11+** and [**uv**](https://docs.astral.sh/uv/).
- **Node.js**, if your agent has a `ui.tsx` (LangGraph uses it to build your generative UI).

## Run it locally

Try Graphport with the [travel planner](examples/travel-planner/), an example agent that uses
generative UI, interrupts with their own components, and a final result. You'll need an OpenAI API
key.

1. **Get the code:**

   ```bash
   git clone https://github.com/ahmad2b/graphport.git
   ```

   ```bash
   cd graphport/graphport-py && uv sync
   ```

2. **Start the example agent:**

   ```bash
   cd examples/travel-planner && npm install
   ```

   ```bash
   cp -i .env.example .env
   ```

   Put your key in `.env` (`OPENAI_API_KEY=...`). If you already have a `.env`, `cp -i` asks
   before replacing it: answer `n` to keep yours. Then:

   ```bash
   uv run langgraph dev --no-browser --no-reload
   ```

   Graphport is now at `http://localhost:2024/graphport/mcp`. Restart the server after changing
   your agent or Graphport.

3. **Run the health check** in a second terminal, from `graphport-py`:

   ```bash
   uv run python tests/conformance.py http://localhost:2024 travel
   ```

   It confirms Graphport is set up the way ChatGPT and Claude expect, and runs a full trip with the
   agent. Every line should read `PASS` (one `WARN` is expected).

To try it in ChatGPT, [connect it](#connect-chatgpt-and-claude) through a tunnel and ask: *Plan a
trip to Lisbon.*

## Add it to your agent

1. **Get the code** (above), then add it to your agent's project:

   ```bash
   uv add --editable /path/to/graphport/graphport-py
   ```

2. **Add one line** to your `langgraph.json`:

   ```json
   {
     "graphs": { "agent": "./agent.py:graph" },
     "ui": { "agent": "./ui.tsx" },
     "http": { "app": "graphport:app" }
   }
   ```

   `"ui"` is optional: without it, your agent works through text, and its interrupts still show
   their question and buttons.

3. **Start your server** as usual. Graphport serves MCP at `/graphport/mcp`; the Agent Server's
   built-in `/mcp` stays as it is.

## Connect ChatGPT and Claude

1. **Give your server a public HTTPS address.** Use your deployment's address, or, on your machine,
   a tunnel. Any tunnel works, for example:

   ```bash
   ssh -p 443 -R0:localhost:2024 a.pinggy.io
   ```

2. **Allow that hostname** (without `https://`) and restart the server:

   ```bash
   GRAPHPORT_ALLOWED_HOSTS=abcde.free.pinggy.net uv run langgraph dev --no-browser --no-reload
   ```

3. **Add it as a plugin**, with the URL `https://<your-host>/graphport/mcp` and no authentication:
   - **ChatGPT:** [chatgpt.com/plugins](https://chatgpt.com/plugins) → **+** → **Add custom MCP
     server**. In a chat, type `@` and pick it. (Some accounts have this under Settings → Apps →
     Advanced → Developer mode.)
   - **Claude:** open **Plugins** in the sidebar and add one with the URL.

After changing your agent's tools or components, refresh the plugin and start a new chat: ChatGPT
and Claude cache them.

> **Auth.** A public address exposes your whole Agent Server, including LangGraph's own API, to
> anyone who has it. With `langgraph dev` or a tunnel, nothing is protected, so use test data and
> close the tunnel when you're done. For real users, secure your server with
> [LangGraph's custom auth](https://docs.langchain.com/langsmith/custom-auth). Graphport hasn't been
> tested with it yet, and doesn't yet support the OAuth sign-in ChatGPT and Claude use.

## Tools

`start_run`, `resume_run` and `get_thread` open your agent's screen. The rest let ChatGPT and
Claude work with your agent's threads and runs.

| Tool | What it does |
|---|---|
| `list_agents` | Your graphs, with the input each one expects. |
| `start_run` | Sends the person's message to an agent, on a new or existing thread, and waits for the result. |
| `resume_run` | Answers an interrupt with what the person said. When several are open, `interrupt_id` says which one. |
| `get_thread` | Where a thread stands: its state, what runs next, open interrupts. With `run_id`, it follows that run. |
| `get_thread_history` | Past checkpoints of a thread. |
| `list_threads` | Recent threads. |
| `list_runs` | A thread's runs, newest first. |
| `cancel_run` | Stops a run and returns where the thread stands afterwards. |
| `screen_action` | For your agent's screen, to send a click or an answer. Marked app-only, so hosts that support that hide it from their model. |

While an interrupt is open, `start_run` is refused with the open question, so ChatGPT or Claude
answers it with `resume_run`. They're also told to pass the person's words on unchanged, and never
to answer interrupts for the person.

## How Graphport serves your UI

Graphport uses your agent's [generative UI](https://docs.langchain.com/langsmith/generative-ui-react)
as it is: the components in your `ui.tsx`, registered under `"ui"` in `langgraph.json`.

| Your agent | ChatGPT and Claude show |
|---|---|
| `push_ui_message("name", props)` | That component, with the reply of the run that pushed it. |
| `interrupt({"type": "name", ...})` | That component, with the payload as props. Its `submit(null, {command: {resume: value}})` resumes the run. |
| `interrupt(...)` with no matching component | The question (a string, or the payload's `title`), with its `"actions"` as buttons. A pick comes back as `{"action": "approve"}`. Without actions, the person answers in the conversation. |
| `interrupt({..., "answer_on": "screen"})` | The screen only: ChatGPT and Claude send the person to it, and their own `resume_run` is refused. Use it for decisions like an approval. |

Each answer from a screen is tied to its interrupt's id, so an old screen or a double click can't
answer twice. Screen-only answers rely on the host hiding `screen_action` from its model, so don't
treat them as a security control.

In your components, `useStreamContext()` provides `values`, `messages`, `interrupt`, `isLoading`,
`submit()` and `stop()`. It doesn't stream tokens, branch, or give access to the LangGraph client.

### Components in ChatGPT and Claude

Most components from a LangGraph web app work as they are. ChatGPT and Claude run them in a
locked-down frame, so a few things differ:

- **No `<form>` submit.** The frame blocks it. Use buttons and the Enter key.
- **Declare other sites.** Images, fonts, scripts or map tiles from another site need its origin
  in `GRAPHPORT_RESOURCE_DOMAINS`, and `fetch` calls in `GRAPHPORT_CONNECT_DOMAINS`. Better: fetch
  data in your agent and pass it as props.
- **No framework-only pieces**, like `next/image`, `next/link` or server components.
- **Overlays may lose styles.** Components render in a shadow root, so popovers or modals that
  portal to `document.body` end up outside it.
- **Light theme only for now.**

## Configuration

Environment variables of the Agent Server, for example in its `.env`:

| Variable | Default | What it's for |
|---|---|---|
| `GRAPHPORT_ALLOWED_HOSTS` | localhost only | Public hostnames the server may be reached at, comma-separated. |
| `GRAPHPORT_ALLOWED_ORIGINS` | `https://claude.ai,https://chatgpt.com` | Browser origins allowed to call the server. |
| `GRAPHPORT_RESOURCE_DOMAINS` | none | Origins your components load images, fonts, scripts or styles from, e.g. `https://*.wikimedia.org`. |
| `GRAPHPORT_CONNECT_DOMAINS` | none | Origins your components call with `fetch` or WebSocket. |
| `GRAPHPORT_RUN_WAIT_MS` | `25000` | How long `start_run` and `resume_run` wait before returning "still running"; the screen keeps updating after that. |
| `GRAPHPORT_LOG_REQUESTS` | off | Set to `1` to log each MCP request, for debugging. |

## Develop

Your agent's screen is one page, `graphport/static/agent-ui.html`, built from
[`widget/`](../widget/). It's the same for every agent: Graphport inserts your compiled `ui.tsx`
into it. To rebuild it:

```bash
cd ../widget && npm install && npm run build
```

If a change alters how the page talks to Graphport, bump the version in its address
(`AGENT_UI_URI` in `graphport/__init__.py`, and `CARD` in `tests/conformance.py`): ChatGPT caches
the page by that address.
