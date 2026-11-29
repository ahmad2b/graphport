// Cards for the travel agent, written as ordinary LangGraph generative UI (langgraph.json "ui").
// "destination", "dates" and "activities" render the agent's interrupts of the same type and answer them
// with useStreamContext().submit(null, { command: { resume } }); "trip" is pushed by create_trip.
// The same file works in a LangGraph web frontend and, through Graphport, in ChatGPT and Claude.
import * as React from "react";
import L from "leaflet";
import { useStreamContext } from "@langchain/langgraph-sdk/react-ui";
import { LEAFLET_CSS } from "./leaflet-css";

type Place = { name: string; label?: string; lat: number; lon: number; kind?: string };
type Option = { title: string; summary?: string; image?: string | null; url?: string; lat?: number; lon?: number };

// Map tiles come from OpenStreetMap; hosts that sandbox the card must allow this origin
// (Graphport: GRAPHPORT_RESOURCE_DOMAINS, together with the Wikipedia photo host *.wikimedia.org).
const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a>';

const CSS = `
.cc { font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; color: #1f2328; background: #fff;
      border: 1px solid #d8dee4; border-radius: 14px; padding: 14px; display: grid; gap: 12px; max-width: 640px; }
.cc h3 { margin: 0; font-size: 16px; font-weight: 650; }
.cc .sub { color: #656d76; font-size: 13px; margin-top: 2px; }
.cc .row { display: flex; gap: 8px; align-items: center; }
.cc input { flex: 1; font: inherit; padding: 8px 10px; border: 1px solid #d0d7de; border-radius: 8px; min-width: 0; }
.cc button { font: inherit; padding: 8px 14px; border-radius: 8px; border: 1px solid #d0d7de; background: #fff;
             color: #1f2328; cursor: pointer; white-space: nowrap; }
.cc button.primary { background: #0969da; border-color: #0969da; color: #fff; font-weight: 600; }
.cc button:disabled { opacity: .55; cursor: default; }
.cc .map { height: 260px; border-radius: 10px; overflow: hidden; border: 1px solid #d8dee4; }
.cc .list { display: grid; gap: 6px; max-height: 190px; overflow: auto; }
.cc .place { text-align: left; display: grid; gap: 1px; padding: 8px 10px; }
.cc .place.on { border-color: #e8590c; box-shadow: 0 0 0 1px #e8590c inset; background: #fff8f3; }
.cc .place small { color: #656d76; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cc .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 10px; }
.cc .opt { text-align: left; padding: 0; overflow: hidden; display: grid; grid-template-rows: 110px auto; }
.cc .opt img, .cc .opt .ph { width: 100%; height: 110px; object-fit: cover; background: #eef1f4; display: block; }
.cc .opt div.t { padding: 8px 10px; display: grid; gap: 2px; }
.cc .opt b { font-size: 13px; }
.cc .opt small { color: #656d76; font-size: 12px; }
.cc .opt.on { border-color: #1a7f37; box-shadow: 0 0 0 2px #1a7f37 inset; }
.cc .opt.on b::before { content: "✓ "; color: #1a7f37; }
.cc .chips { display: flex; flex-wrap: wrap; gap: 6px; }
.cc .chip { background: #eef6ff; color: #0550ae; border-radius: 999px; padding: 3px 10px; font-size: 12px; }
.cc .note { color: #656d76; font-size: 12px; }
.cc.done { padding: 10px 14px; gap: 2px; }
.cc.done .k { color: #1a7f37; font-weight: 600; font-size: 13px; }
.cc.done .v { color: #1f2328; }
.cc .cal { display: grid; gap: 6px; }
.cc .cal .head { display: flex; justify-content: space-between; align-items: center; font-weight: 600; }
.cc .cal .head button { padding: 4px 10px; }
.cc .cal .days { display: grid; grid-template-columns: repeat(7, 1fr); gap: 2px; text-align: center; }
.cc .cal .dow { color: #656d76; font-size: 12px; padding: 4px 0; }
.cc .cal .d { padding: 7px 0; border: 0; border-radius: 6px; background: none; }
.cc .cal .d:disabled { color: #b6bec7; }
.cc .cal .d.in { background: #ddf4ff; border-radius: 0; }
.cc .cal .d.edge { background: #0969da; color: #fff; font-weight: 600; }
`;

const Frame = ({ map, children }: { map?: boolean; children: React.ReactNode }) => (
  <div className="cc">
    <style>{CSS}</style>
    {map && <style>{LEAFLET_CSS}</style>}
    {children}
  </div>
);

/** An answered step, kept in the conversation after its pause ends (the agent pushes it with
 *  "done": true). */
const Done = ({ label, value }: { label: string; value: React.ReactNode }) => (
  <div className="cc done">
    <style>{CSS}</style>
    <span className="k">✓ {label}</span>
    <span className="v">{value}</span>
  </div>
);

/** Answer the agent's pending interrupt. */
function useResume() {
  const stream = useStreamContext();
  const [sending, setSending] = React.useState<string | null>(null);
  const resume = (value: unknown, label: string) => {
    setSending(label);
    Promise.resolve(stream.submit(null as any, { command: { resume: value } } as any)).catch(() => setSending(null));
  };
  return { sending, resume };
}

/** A tooltip element showing `text` as plain text (Leaflet treats a string as HTML). */
const textNode = (text: string) => Object.assign(document.createElement("span"), { textContent: text });

function PlacesMap(props: { places: Place[]; selected?: number | null; onSelect?: (i: number) => void; interactive?: boolean }) {
  const el = React.useRef<HTMLDivElement>(null);
  const map = React.useRef<L.Map | null>(null);
  const layer = React.useRef<L.LayerGroup | null>(null);
  const interactive = props.interactive ?? true;

  React.useEffect(() => {
    const m = L.map(el.current!, { zoomControl: interactive, dragging: interactive, scrollWheelZoom: false, doubleClickZoom: interactive, touchZoom: interactive });
    L.tileLayer(TILES, { maxZoom: 18, attribution: ATTRIBUTION }).addTo(m);
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    const t = setTimeout(() => m.invalidateSize(), 50); // the card may be measured after mount
    return () => {
      clearTimeout(t);
      m.remove();
    };
  }, []);

  React.useEffect(() => {
    const m = map.current;
    const g = layer.current;
    if (!m || !g) return;
    g.clearLayers();
    props.places.forEach((p, i) => {
      const on = props.selected === i;
      L.circleMarker([p.lat, p.lon], { radius: on ? 10 : 7, color: "#fff", weight: 2, fillColor: on ? "#e8590c" : "#0969da", fillOpacity: 1 })
        .bindTooltip(textNode(p.name)) // place names come from outside data: text, never HTML
        .on("click", () => props.onSelect?.(i))
        .addTo(g);
    });
    const sel = props.selected != null ? props.places[props.selected] : undefined;
    if (sel) m.setView([sel.lat, sel.lon], 11);
    else if (props.places.length) m.fitBounds(L.latLngBounds(props.places.map((p) => [p.lat, p.lon] as [number, number])), { padding: [30, 30], maxZoom: 11 });
    else m.setView([20, 0], 1);
  }, [props.places, props.selected]);

  return <div className="map" ref={el} />;
}

type DestinationProps = { query: string; candidates: Place[]; done?: boolean; label?: string; name?: string };
const Destination = (props: DestinationProps) =>
  props.done ? <Done label="Destination" value={props.label ?? props.name} /> : <DestinationPicker {...props} />;

function DestinationPicker(props: DestinationProps) {
  const { sending, resume } = useResume();
  const [query, setQuery] = React.useState(props.query);
  const [selected, setSelected] = React.useState<number | null>(props.candidates.length ? 0 : null);
  const place = selected != null ? props.candidates[selected] : undefined;
  // No <form>: chat apps sandbox the card without "allow-forms", so a form submit is blocked.
  const search = () => query.trim() && !sending && resume({ query: query.trim() }, "Searching…");

  return (
    <Frame map>
      <div>
        <h3>Where to?</h3>
        <div className="sub">Pick your destination on the map, or search again.</div>
      </div>
      <div className="row">
        <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} placeholder="City, region or landmark" />
        <button disabled={!!sending} onClick={search}>Search</button>
      </div>
      <PlacesMap places={props.candidates} selected={selected} onSelect={setSelected} />
      {props.candidates.length ? (
        <div className="list">
          {props.candidates.map((p, i) => (
            <button key={`${p.lat},${p.lon}`} className={`place ${i === selected ? "on" : ""}`} onClick={() => setSelected(i)} disabled={!!sending}>
              <b>{p.name}</b>
              <small>{p.label}</small>
            </button>
          ))}
        </div>
      ) : (
        <div className="note">No places found for “{props.query}”. Try another search.</div>
      )}
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button className="primary" disabled={!place || !!sending} onClick={() => place && resume(place, `Going to ${place.name}…`)}>
          {sending ?? (place ? `Go to ${place.name}` : "Pick a place")}
        </button>
      </div>
    </Frame>
  );
}

type ActivitiesProps = { place: string; options: Option[]; done?: boolean; picked?: string[] };
const Activities = (props: ActivitiesProps) =>
  props.done ? <Done label="Things to do" value={props.picked?.length ? props.picked.join(" · ") : "Skipped"} /> : <ActivitiesPicker {...props} />;

function ActivitiesPicker(props: ActivitiesProps) {
  const { sending, resume } = useResume();
  const [picked, setPicked] = React.useState<string[]>([]);
  const toggle = (t: string) => setPicked((p) => (p.includes(t) ? p.filter((x) => x !== t) : [...p, t]));

  return (
    <Frame>
      <div>
        <h3>Things to do in {props.place}</h3>
        <div className="sub">Pick what you'd like to see. From Wikipedia, near your destination.</div>
      </div>
      {!props.options.length && <div className="note">No places found nearby. Skip this step to continue.</div>}
      <div className="grid">
        {props.options.map((o) => (
          <button key={o.title} className={`opt ${picked.includes(o.title) ? "on" : ""}`} onClick={() => toggle(o.title)} disabled={!!sending}>
            {o.image ? <img src={o.image} alt="" loading="lazy" /> : <div className="ph" />}
            <div className="t">
              <b>{o.title}</b>
              {o.summary && <small>{o.summary}</small>}
            </div>
          </button>
        ))}
      </div>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button disabled={!!sending} onClick={() => resume({ selected: [] }, "Skipping…")}>Skip</button>
        <button className="primary" disabled={!picked.length || !!sending} onClick={() => resume({ selected: picked }, "Adding…")}>
          {sending ?? (picked.length ? `Add ${picked.length} to my trip` : "Pick some")}
        </button>
      </div>
    </Frame>
  );
}

/** YYYY-MM-DD for a local date (toISOString would shift it to UTC). */
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const nightsBetween = (a: string, b: string) => Math.round((new Date(`${b}T00:00:00`).getTime() - new Date(`${a}T00:00:00`).getTime()) / 86_400_000);

type DatesProps = { destination: string; today?: string; done?: boolean; start_date?: string; end_date?: string };
function Dates(props: DatesProps) {
  if (!(props.done && props.start_date && props.end_date)) return <DatesPicker {...props} />;
  const n = nightsBetween(props.start_date, props.end_date);
  return <Done label="Dates" value={`${fmt(props.start_date)} → ${fmt(props.end_date)}${n > 0 ? ` · ${n} night${n === 1 ? "" : "s"}` : ""}`} />;
}

function DatesPicker(props: DatesProps) {
  const { sending, resume } = useResume();
  const today = props.today ?? iso(new Date());
  // Dates the user already gave (the agent passes them) start out selected; otherwise none.
  const given = props.start_date && props.end_date && props.start_date >= today ? props : null;
  const [month, setMonth] = React.useState(() => {
    const t = new Date(`${given?.start_date ?? today}T00:00:00`);
    return new Date(t.getFullYear(), t.getMonth(), 1);
  });
  const [start, setStart] = React.useState<string | null>(given?.start_date ?? null);
  const [end, setEnd] = React.useState<string | null>(given?.end_date ?? null);

  const pick = (d: string) => {
    if (!start || end || d < start) return setStart(d), setEnd(null);
    setEnd(d);
  };
  const first = month.getDay(); // 0 = Sunday
  const count = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const cells = [...Array(first).fill(null), ...Array.from({ length: count }, (_, i) => iso(new Date(month.getFullYear(), month.getMonth(), i + 1)))];
  const shift = (n: number) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const n = start && end ? nightsBetween(start, end) : 0;

  return (
    <Frame>
      <div>
        <h3>When are you going to {props.destination}?</h3>
        <div className="sub">{given ? "Your dates are selected. Change them or confirm." : "Pick your arrival day, then your departure day."}</div>
      </div>
      <div className="cal">
        <div className="head">
          <button onClick={() => shift(-1)} disabled={month <= new Date(`${today.slice(0, 7)}-01T00:00:00`)}>‹</button>
          <span>{month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</span>
          <button onClick={() => shift(1)}>›</button>
        </div>
        <div className="days">
          {["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"].map((d) => (
            <span key={d} className="dow">{d}</span>
          ))}
          {cells.map((d, i) =>
            d ? (
              <button
                key={d}
                className={`d ${d === start || d === end ? "edge" : ""} ${start && end && d > start && d < end ? "in" : ""}`}
                disabled={d < today || !!sending}
                onClick={() => pick(d)}
              >
                {Number(d.slice(8))}
              </button>
            ) : (
              <span key={`b${i}`} />
            ),
          )}
        </div>
      </div>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span className="note">{start ? `${fmt(start)}${end ? ` → ${fmt(end)} · ${n} night${n === 1 ? "" : "s"}` : " → pick a departure day"}` : "No dates picked yet"}</span>
        <button className="primary" disabled={!start || !end || !!sending} onClick={() => resume({ start_date: start, end_date: end }, "Saving…")}>
          {sending ?? "Use these dates"}
        </button>
      </div>
    </Frame>
  );
}

const fmt = (d: string) => {
  const date = new Date(`${d}T00:00:00`);
  return isNaN(date.getTime()) ? d : date.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
};

function Trip(props: { destination: string; lat: number; lon: number; start_date: string; end_date: string; activities: string[] }) {
  const nights = nightsBetween(props.start_date, props.end_date);
  return (
    <Frame map>
      <div>
        <h3>Your trip to {props.destination}</h3>
        <div className="sub">
          {fmt(props.start_date)} → {fmt(props.end_date)}
          {nights > 0 ? ` · ${nights} night${nights === 1 ? "" : "s"}` : ""}
        </div>
      </div>
      <PlacesMap places={[{ name: props.destination, lat: props.lat, lon: props.lon }]} selected={0} interactive={false} />
      {props.activities?.length ? (
        <div className="chips">
          {props.activities.map((a) => (
            <span key={a} className="chip">{a}</span>
          ))}
        </div>
      ) : (
        <div className="note">No activities picked yet.</div>
      )}
    </Frame>
  );
}

export default {
  destination: Destination,
  dates: Dates,
  activities: Activities,
  trip: Trip,
};
