"""Travel planner: a LangGraph agent whose cards work in ChatGPT and Claude through Graphport.

The trip flow comes from Canvas Callback (a fixed destination -> dates -> activities chain). Here it
is a tool-calling agent: the model decides what's missing, so "Lisbon in May, I like museums"
skips the steps the user already answered.

Tools are real capabilities. Where the user has to choose, the tool pauses with an interrupt and
the matching card (named by the payload's "type", from ui.tsx) asks them:
  find_destination      place search (OpenStreetMap Nominatim); the user picks on a map
  choose_dates          the user picks dates on a calendar (pre-filled with any dates they gave)
  recommend_activities  places to visit nearby (Wikipedia); the user picks what to see
  create_trip           saves the trip and shows the trip card
Each answered step stays visible as a small confirmed card (pushed with "done": True).
"""

from __future__ import annotations

import functools
from datetime import date
from typing import Annotated, Any, NotRequired, Sequence

import httpx
from dotenv import load_dotenv
from langchain.agents import AgentState, create_agent
from langchain.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.config import get_config
from langgraph.graph.ui import AnyUIMessage, push_ui_message, ui_message_reducer
from langgraph.types import interrupt

load_dotenv()

# Nominatim and Wikipedia both ask clients to identify themselves.
HTTP = httpx.Client(timeout=15, headers={"User-Agent": "graphport-travel-example/0.1"})


class TravelState(AgentState):
    # The cards this agent pushed. Internal state, not input: NotRequired keeps it out of the
    # agent's required input schema (hosts read that to decide what to send).
    ui: NotRequired[Annotated[Sequence[AnyUIMessage], ui_message_reducer]]


# ---- Data sources (real APIs, no keys) -----------------------------------------------------


@functools.lru_cache(maxsize=256)
def _search_places(query: str) -> tuple[dict[str, Any], ...]:
    """OpenStreetMap Nominatim search. Cached: a resumed tool re-runs from the top, and
    Nominatim allows about one request per second."""
    rows = HTTP.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "jsonv2", "limit": 6, "accept-language": "en"},
    ).json()
    seen: set[str] = set()
    rows = [r for r in rows if not (r["display_name"] in seen or seen.add(r["display_name"]))]  # OSM lists a city and its municipality
    return tuple(
        {
            "name": r["name"] or r["display_name"].split(",")[0],
            "label": r["display_name"],
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "kind": r.get("addresstype") or r.get("type"),
        }
        for r in rows
    )


# Wikipedia's "nearby" also returns courts, ministries and historical events. Keep articles whose
# short description (from Wikidata, e.g. "castle in Lisbon, Portugal") is a place people visit.
_VISITABLE = (
    "museum", "gallery", "castle", "palace", "fortress", "fort", "tower", "monastery", "convent",
    "cathedral", "basilica", "church", "chapel", "mosque", "temple", "synagogue", "park", "garden",
    "beach", "square", "plaza", "monument", "memorial", "viewpoint", "bridge", "market", "zoo",
    "aquarium", "theatre", "theater", "opera", "stadium", "lighthouse", "neighbourhood",
    "neighborhood", "district", "quarter", "street", "promenade", "waterfront", "island", "lake",
    "mountain", "hill", "cave", "waterfall", "national park", "reserve", "landmark", "attraction",
)


# Administrative areas ("District of Portugal", "civil parish in ...") aren't things to do.
_ADMINISTRATIVE = ("district of", "municipality", "civil parish", "parish", "region of", "county", "province")


@functools.lru_cache(maxsize=256)
def _places_nearby(lat: float, lon: float) -> tuple[dict[str, Any], ...]:
    """Places worth visiting within 10 km, from Wikipedia's geosearch, with a photo."""
    data = HTTP.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "format": "json",
            "generator": "geosearch",
            "ggscoord": f"{lat}|{lon}",
            "ggsradius": 10000,
            "ggslimit": 60,
            "prop": "pageimages|description|coordinates|info",
            "inprop": "url",
            "piprop": "thumbnail",
            "pithumbsize": 480,
        },
    ).json()
    pages = list((data.get("query") or {}).get("pages", {}).values())
    visitable = [
        p
        for p in pages
        if any(w in (d := (p.get("description") or "").lower()) for w in _VISITABLE)
        and not d.startswith(_ADMINISTRATIVE)
    ]
    visitable.sort(key=lambda p: ("thumbnail" not in p, p.get("index", 99)))  # with a photo first
    return tuple(
        {
            "title": p["title"],
            "summary": (lambda d: d[:1].upper() + d[1:])(p.get("description") or ""),
            "image": (p.get("thumbnail") or {}).get("source"),
            "url": p.get("fullurl"),
            "lat": (p.get("coordinates") or [{}])[0].get("lat"),
            "lon": (p.get("coordinates") or [{}])[0].get("lon"),
        }
        for p in visitable[:9]
    )


def _lookup(fetch, *args) -> list[dict[str, Any]]:
    """Call a data source; on a network or service error return nothing, so the card shows "no
    results, try again" instead of the whole run failing. Failures aren't cached (lru_cache only
    stores results)."""
    try:
        return list(fetch(*args))
    except (httpx.HTTPError, ValueError, KeyError):
        return []


# ---- Tools ---------------------------------------------------------------------------------


@tool
def find_destination(query: str) -> dict[str, Any]:
    """Search for the place the user wants to travel to and let them pick it on a map.
    Call this whenever the destination isn't confirmed yet, with the user's own words as the query.
    Returns the place the user chose: name, label, lat, lon."""
    while True:
        candidates = _lookup(_search_places, query)
        answer = interrupt({"type": "destination", "query": query, "candidates": candidates})
        # The map card answers with a place, or with a new search ({"query": ...}). Typed answers
        # (from the chat) are treated as a new search unless they match a candidate.
        if isinstance(answer, dict) and "lat" in answer and "lon" in answer:
            place = {k: answer.get(k) for k in ("name", "label", "lat", "lon")}
            break
        text = answer.get("query") if isinstance(answer, dict) else str(answer)
        place = next((c for c in candidates if text and text.lower() in (c["name"].lower(), c["label"].lower())), None)
        if place:
            break
        query = text or query
    _show("destination", {**place, "done": True})
    # The user may have searched for somewhere else in the card: their pick wins over their first message.
    return {**place, "note": "The user confirmed this destination on the map. Use it as is."}


@tool
def choose_dates(destination: str, start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
    """Let the user pick their travel dates on a calendar. Returns start_date and end_date
    (YYYY-MM-DD). If the user mentioned dates, pass them as start_date / end_date (YYYY-MM-DD):
    the calendar opens with them selected, so confirming is one click. Otherwise leave them out."""
    def valid(d: str | None) -> str | None:
        try:
            return date.fromisoformat(d).isoformat() if d else None
        except ValueError:
            return None

    start, end = valid(start_date), valid(end_date)
    prefill = {"start_date": start, "end_date": end} if start and end and start <= end else {}
    answer = interrupt({"type": "dates", "destination": destination, "today": date.today().isoformat(), **prefill})
    if isinstance(answer, dict) and answer.get("start_date") and answer.get("end_date"):
        dates = {"start_date": str(answer["start_date"]), "end_date": str(answer["end_date"])}
        _show("dates", {**dates, "done": True})
        return dates
    # Typed in the chat instead (the host model answered the pause): let the model read it.
    return {"typed": str(answer), "note": "The user typed their dates; convert them to YYYY-MM-DD."}


@tool
def recommend_activities(place: str, lat: float, lon: float) -> list[str]:
    """Recommend things to do near the confirmed destination and let the user choose.
    Call after the destination is confirmed. Returns the titles the user picked."""
    options = _lookup(_places_nearby, lat, lon)
    answer = interrupt({"type": "activities", "place": place, "options": options})
    picked = answer.get("selected", []) if isinstance(answer, dict) else answer
    picked = [picked] if isinstance(picked, str) else list(picked or [])
    _show("activities", {"place": place, "picked": picked, "done": True})
    return picked


# return_direct: the trip card is the answer. Ending here leaves no extra model reply that could
# contradict the choices the person just confirmed in the cards.
@tool(return_direct=True)
def create_trip(
    destination: str, lat: float, lon: float, start_date: str, end_date: str, activities: list[str]
) -> dict[str, Any]:
    """Create the trip once the destination, the dates (YYYY-MM-DD) and the activities are known."""
    trip = {
        "destination": destination,
        "lat": lat,
        "lon": lon,
        "start_date": start_date,
        "end_date": end_date,
        "activities": activities,
    }
    _show("trip", trip)
    return trip


def _show(name: str, props: dict[str, Any]) -> None:
    """Push a card into the thread's UI state. Answered steps are pushed too ("done": True), so
    they stay visible after their pause ends, in any LangGraph frontend and after a reload. Tagged
    with the server's run id: inside a tool, the config's own run_id is the tool call's."""
    run_id = (get_config().get("metadata") or {}).get("run_id")
    push_ui_message(name, props, metadata={"run_id": run_id} if run_id else None)


SYSTEM_PROMPT = (
    "You are a travel planner. To plan a trip you need a confirmed destination, travel dates "
    "and activities. Get the destination with find_destination, the dates with choose_dates "
    "and the activities with recommend_activities; the user makes those choices in a card, so "
    "don't list the options in your reply. What those tools return is the user's final "
    "choice, even if it differs from what they first asked for: never search again to "
    "'correct' it. When you have all three, call create_trip. Skip whatever the user already "
    "told you; if you do show the calendar anyway, pass any dates the user gave so they're "
    "pre-selected. Keep replies short."
)


graph = create_agent(
    # A small, fast model with minimal reasoning: each step only picks the next tool, and the
    # person makes the real choices in the cards.
    model=ChatOpenAI(model="gpt-5-nano", reasoning_effort="minimal"),
    tools=[find_destination, choose_dates, recommend_activities, create_trip],
    state_schema=TravelState,
    system_prompt=SYSTEM_PROMPT,
)
