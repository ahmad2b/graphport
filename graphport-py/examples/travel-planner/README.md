# Travel planner

A LangGraph travel agent whose cards work inside ChatGPT and Claude through Graphport. Ask it to
plan a trip and it walks you through it in the chat:

```
"Plan a trip to Lisbon"
  → a map:       search, pick the place, confirm
  → a calendar:  pick your dates (pre-filled if you already gave them)
  → photo cards: pick the places you want to see
  → your trip:   dates, nights, map and picks, in one card
```

It skips whatever you already said: "Plan a trip to Kyoto from April 3 to 8, I like temples" goes
straight to the map and then the activities.

The trip flow comes from [Canvas Callback](https://github.com/ahmad2b/canvas-callback), which built
it as a web app. Here it's a standard LangGraph agent with its screens in `ui.tsx`, so the same
experience runs as an app inside ChatGPT and Claude instead.

## How it's built

| File | What it does |
|---|---|
| `main.py` | `create_agent` with four tools. Where you have to choose, the tool pauses with an `interrupt` whose `type` names the card to show. |
| `ui.tsx` | The cards: `destination` (Leaflet map), `dates` (calendar), `activities` (photo grid), `trip`. They answer the pause with `useStreamContext().submit(null, {command: {resume}})`, as in any LangGraph frontend. |
| `langgraph.json` | The graph, the UI file, and the one Graphport line: `"http": {"app": "graphport:app"}`. |

| Tool | Data | Card |
|---|---|---|
| `find_destination` | OpenStreetMap place search | map with the matches; search again from the card |
| `choose_dates` | none (dates you gave are pre-filled) | calendar |
| `recommend_activities` | Wikipedia places nearby, with photos | photo grid |
| `create_trip` | none | trip card |

No API keys are needed for places or photos. The cards load map tiles and photos from other
sites, so `.env` allows them:
`GRAPHPORT_RESOURCE_DOMAINS=https://tile.openstreetmap.org,https://*.wikimedia.org`.

## Run it

You need an OpenAI API key, Node.js (LangGraph uses it to build `ui.tsx`) and
[uv](https://docs.astral.sh/uv/).

```bash
cp -i .env.example .env
```

Set `OPENAI_API_KEY` in `.env` (the LangSmith keys are optional). If you already have a `.env`,
`cp -i` asks before replacing it: answer `n` to keep yours. Then:

```bash
npm install
```

```bash
uv sync
```

```bash
uv run langgraph dev --no-browser --no-reload
```

The agent's MCP endpoint is `http://localhost:2024/graphport/mcp`. To use it from ChatGPT or Claude,
see [Connect ChatGPT and Claude](../../README.md#connect-chatgpt-and-claude) in the graphport-py README.

Map data © OpenStreetMap contributors. Photos and descriptions from Wikipedia and Wikimedia Commons.
