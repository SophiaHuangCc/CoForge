import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { CalendarDays } from "lucide-react";
import { useConnectionReads } from "./connection";

type Activity = { start: string; end: string; days: { day: string; chats: number }[] };
const dayMs = 86400000;
const month = new Intl.DateTimeFormat("en", { month: "short", timeZone: "UTC" });
const fullDate = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });

function Calendar({ activity }: { activity: Activity }) {
  const start = Date.parse(activity.start + "T00:00:00Z");
  const end = Date.parse(activity.end + "T00:00:00Z");
  const length = Math.round((end - start) / dayMs) + 1;
  const offset = (new Date(start).getUTCDay() + 6) % 7;
  const weeks = Math.ceil((length + offset) / 7);
  const counts = new Map(activity.days.map(row => [row.day, row.chats]));
  const [selected, setSelected] = useState(length - 1);
  const [hovered, setHovered] = useState<number | null>(null);
  const grid = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const dates = Array.from({ length }, (_, index) => new Date(start + index * dayMs));
  const count = (date: Date) => counts.get(date.toISOString().slice(0, 10)) || 0;
  const description = (date: Date) => `${fullDate.format(date)} · ${count(date)} ${count(date) === 1 ? "chat" : "chats"} updated`;
  useEffect(() => {
    if (scroller.current) scroller.current.scrollLeft = scroller.current.scrollWidth;
  }, [end]);

  function move(event: KeyboardEvent<HTMLElement>, index: number) {
    const moves: Record<string, number> = { ArrowUp: index - 1, ArrowDown: index + 1, ArrowLeft: index - 7,
      ArrowRight: index + 7, Home: 0, End: length - 1 };
    if (!(event.key in moves)) return;
    event.preventDefault();
    const next = Math.max(0, Math.min(length - 1, moves[event.key]));
    grid.current?.querySelector<HTMLElement>(`[data-index="${next}"]`)?.focus();
  }
  const monthLabels = dates.flatMap((date, index) => {
    if (date.getUTCDate() !== 1 && !(index === 0 && date.getUTCDate() <= 14)) return [];
    const week = Math.floor((index + offset) / 7);
    return week < weeks - 1 ? [<span key={index} style={{ gridColumn: week + 1 }}>{month.format(date)}</span>] : [];
  });
  return <>
    <div className="cf-cal-body">
      <div className="cf-cal-weekdays" aria-hidden="true"><span>Mon</span><span>Wed</span><span>Fri</span></div>
      <div className="cf-cal-scroller" ref={scroller}><div className="cf-cal-plot">
        <div className="cf-cal-months" aria-hidden="true" style={{ gridTemplateColumns: `repeat(${weeks}, 1fr)` }}>{monthLabels}</div>
        <div className="cf-cal-grid" ref={grid} role="grid" aria-label="Daily chat updates, UTC" aria-colcount={weeks} aria-rowcount={7}
          onPointerLeave={() => setHovered(null)} style={{ gridTemplateColumns: `repeat(${weeks}, 1fr)` }}>
          {Array.from({ length: 7 }, (_, row) => <div key={row} role="row" aria-rowindex={row + 1} className="cf-cal-row">
            {dates.map((date, i) => (i + offset) % 7 === row && <span key={i} role="gridcell" className="cf-cal-day" data-index={i}
              data-level={Math.min(4, count(date))} aria-label={description(date)} aria-selected={selected === i}
              aria-colindex={Math.floor((i + offset) / 7) + 1} tabIndex={selected === i ? 0 : -1}
              style={{ gridColumn: Math.floor((i + offset) / 7) + 1, gridRow: row + 1 }}
              onFocus={() => { setSelected(i); setHovered(null); }} onClick={event => event.currentTarget.focus()}
              onPointerEnter={() => setHovered(i)} onKeyDown={event => move(event, i)} />)}
          </div>)}
        </div>
      </div></div>
    </div>
    <div className="cf-cal-foot">
      <span>{description(dates[hovered ?? selected])} <small>UTC</small></span>
      <div className="cf-cal-legend" aria-label="Daily counts from zero to four or more chats">
        <span>0</span>{[0, 1, 2, 3, 4].map(level => <i aria-hidden="true" key={level} data-level={level} />)}<span>4+</span>
      </div>
    </div>
  </>;
}

export function ProjectActivity({ wid, version }: { wid: string; version: string }) {
  const { read } = useConnectionReads();
  const [data, setData] = useState<Activity | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const today = new Date().toISOString().slice(0, 10);
  useEffect(() => {
    const controller = new AbortController();
    setData(null); setFailed(false);
    void read<Activity>(`/workspaces/${wid}/activity`, controller.signal).then(next => {
      if (!controller.signal.aborted) setData(next);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [wid, version, today, attempt, read]);
  return <section className="cf-activity" aria-label="Project activity">
    <div className="cf-cal-heading"><h2><CalendarDays size={18} aria-hidden="true" />Project activity</h2>
      {data && <span>{data.days.length} active {data.days.length === 1 ? "day" : "days"} in the past year</span>}</div>
    {data ? <Calendar key={data.end} activity={data} /> : failed
      ? <button type="button" className="text-button" onClick={() => retry(n => n + 1)}>Retry loading activity</button>
      : <p className="cf-small" role="status">Loading activity…</p>}
  </section>;
}
