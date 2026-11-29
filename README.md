# Graphport

**Turn your LangGraph agent into an app inside ChatGPT and Claude.**

Graphport turns your LangGraph agent into an AI App, so people use it inside ChatGPT and Claude the way you designed it.

https://github.com/user-attachments/assets/67c9b960-f218-4d3d-b9f0-d3e8fd67eb06



Your generative UI renders in the conversation, each `interrupt()` opens as a screen, and a click resumes the run with `Command(resume=...)`. Graphport mounts on your Agent Server with one line in `langgraph.json`, with no changes to your agent. 

Your agent reaches the [hundreds of millions of people](https://openai.com/index/introducing-apps-in-chatgpt/) who use ChatGPT and Claude, on the web, on their desktops and on their phones, without you building a frontend for any of them.

## How it differs from LangGraph's built-in MCP

The Agent Server's built-in MCP endpoint (`/mcp`) makes your agent a **tool**: ChatGPT and Claude send it a message and read back its reply. That's the right fit when your agent is one step in someone else's task.

Graphport makes your agent an **app**. People use the whole agent, with its state, its interrupts and its UI, inside the conversation, the way they would in a frontend you built for it.

## Features

### For the people using your agent

- **Generative UI.** The components you register under `"ui"` in `langgraph.json` and send with `push_ui_message` render inside ChatGPT and Claude, interactive as in your own frontend.
- **`interrupt()` as a screen.** The component whose name matches the interrupt's `type` opens with its payload as props. Without one, the interrupt's question appears with buttons for its `actions`.
- **`Command(resume=...)` from a click.** An answer on the screen resumes the run directly, without going through the chat model. Each answer is tied to its interrupt's id, so an old screen or a double click can't answer twice.
- **Runs followed to the end.** The screen keeps updating while your agent works. When the run finishes, ChatGPT and Claude are told what the person chose and what your agent returned, so the conversation picks up from your agent's result.
- **Human-in-the-loop.** The model is instructed never to answer your agent's interrupts for the person. For decisions the person must make themselves, like an approval, add `"answer_on": "screen"` to the interrupt's payload: ChatGPT and Claude are told to send the person to the screen, and if the model tries to answer anyway, Graphport refuses. Only the screen can resume that interrupt, through a tool that ChatGPT and Claude hide from their model.

### For you, building it

- **Works with any graph.** No `ui.tsx` yet? Your agent works through text, and its interrupts still show their question and buttons. Add generative UI when a step needs it.
- **Your LangGraph API, as tools.** ChatGPT and Claude can list your graphs, start and resume runs, read a thread's state and history, and cancel a run.
- **`useStreamContext()` in your components.** Components read `values`, `messages` and `interrupt`, and call `submit()`, as they do in a LangGraph React frontend.
- **Mounted as a custom route.** Graphport runs inside your Agent Server through `"http": {"app": ...}` and calls its API in the same process. No extra service, no database: your threads and state stay where they are.
- **Built on MCP Apps.** The open standard ChatGPT and Claude share, so one agent works in both.

## Get started

Graphport runs inside a Python Agent Server (`langgraph-api` 0.18 or newer), straight from this repository:

```bash
git clone https://github.com/ahmad2b/graphport.git
```

- **See it work.** [Run it locally](graphport-py/README.md#run-it-locally) with the travel planner, the agent in the video: start it, run the health check, and try it in ChatGPT.
- **Add it to your agent.** [Add Graphport to your project](graphport-py/README.md#add-it-to-your-agent) and one line to your `langgraph.json`:

  ```json
  "http": { "app": "graphport:app" }
  ```

  Then [connect ChatGPT and Claude](graphport-py/README.md#connect-chatgpt-and-claude).

Tools, settings and how Graphport serves your UI are in [graphport-py](graphport-py/README.md).

## Status

Works today in **ChatGPT on the web**. In **Claude**, your agent works through text; its generative
UI didn't appear in our test. Phones aren't tested yet. Next: sign-in (which listing in ChatGPT's
and Claude's directories usually needs), a PyPI release and a LangGraph.js version.

## Resources

**LangGraph**
- [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts): `interrupt()` and `Command(resume=...)`
- [Generative UI](https://docs.langchain.com/langsmith/generative-ui-react): `ui.tsx`, `push_ui_message` and `useStreamContext()`
- [Agent Server](https://docs.langchain.com/langsmith/agent-server)
- [Custom routes](https://docs.langchain.com/langsmith/custom-routes): how `"http": {"app": ...}` mounts Graphport
- [Agent Server's MCP endpoint](https://docs.langchain.com/langsmith/server-mcp): the built-in `/mcp`
- [Run a local server](https://docs.langchain.com/oss/python/langgraph/local-server): `langgraph dev`

**MCP**
- [MCP specification](https://modelcontextprotocol.io/specification)
- [MCP Apps](https://modelcontextprotocol.io/seps/1865-mcp-apps-interactive-user-interfaces-for-mcp): the standard Graphport's screens are built on
- [MCP Apps in the Python SDK](https://py.sdk.modelcontextprotocol.io/advanced/apps/)

**ChatGPT and Claude**
- [Building UI for ChatGPT](https://developers.openai.com/plugins/build/chatgpt-ui)
- [Claude: adding custom plugins](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)

## Contributing

Issues and pull requests are welcome.

## Acknowledgements

The travel planner's flow comes from [Canvas Callback](https://github.com/ahmad2b/canvas-callback).

## Connect

Putting a LangGraph agent in front of people inside ChatGPT or Claude? I'd love to hear what you're building, what works, what gets in your way and exchange ideas with the community.

*Share Your Implementation*

Built something with Graphport? Share it, it helps others see what's possible.

- [GitHub](https://github.com/ahmad2b)
- [X](https://x.com/mahmad2b) 
- [LinkedIn](https://www.linkedin.com/in/ahmad2b)

## Repository

- [`graphport-py/`](graphport-py/): Graphport for LangGraph Python Agents, with the example agent and the health check.
- [`widget/`](widget/): the source of the screen page Graphport serves inside ChatGPT and Claude.

## License

MIT
