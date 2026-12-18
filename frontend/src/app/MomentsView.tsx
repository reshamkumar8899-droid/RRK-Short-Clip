import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import toast from "react-hot-toast";
import { ArrowLeft, Check, Film, Plus, RotateCw, Scissors, Star, X } from "lucide-react";
import { call, clock, mediaUrl, type AppClip, type Job, type Lane, type Scan } from "./api";
import HeatGraph from "./HeatGraph";
import { ClipDetail } from "./ClipsTab";

const SIGNALS: { id: Lane; label: string }[] = [
  { id: "replays", label: "Replays" },
  { id: "chat", label: "Live chat" },
  { id: "comments", label: "Comments" },
  { id: "loudness", label: "Loudness" },
  { id: "reactions", label: "Reactions" },
];

/** Polls a background job until it is done or failed. */
export function useJob(id: string, onEnd?: (job: Job) => void) {
  const [job, setJob] = useState<Job | null>(null);
  const ended = useRef(onEnd);
  ended.current = onEnd;
  useEffect(() => {
    if (!id) return setJob(null);
    let stop = false;
    const tick = async () => {
      try {
        const next = await call<Job>("GET", `/jobs/${id}`);
        if (stop) return;
        setJob(next);
        if (next.status === "done" || next.status === "failed") {
          ended.current?.(next);
          return;
        }
      } catch (reason) {
        if (stop) return;
        setJob(null);
        ended.current?.({ id, kind: "scan", status: "failed", percent: 0, stage: "", scan: "", files: [],
          problem: (reason as Error).message, label: "" });
        return;
      }
      setTimeout(() => void tick(), 1500);
    };
    void tick();
    return () => {
      stop = true;
    };
  }, [id]);
  return job;
}

function Stars({ count }: { count: number }) {
  return (
    <span className="stars" aria-label={`${count} of 5 stars`}>
      {[1, 2, 3, 4, 5].map((n) => <Star key={n} size={13} className={n <= count ? "on" : ""} />)}
    </span>
  );
}

/** "12:30" or "1:02:03" or "750" -> seconds. */
function seconds(text: string): number | null {
  const parts = text.trim().split(":").map((part) => part.trim());
  if (!parts.length || parts.length > 3 || parts.some((part) => !/^\d+(\.\d+)?$/.test(part))) return null;
  return parts.reduce((total, part) => total * 60 + Number(part), 0);
}

interface Props {
  id: string;
  close: () => void;
  youtube?: string;
}

export default function MomentsView({ id, close, youtube }: Props) {
  const [scan, setScan] = useState<Scan | null>(null);
  const [missing, setMissing] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [custom, setCustom] = useState<string[]>([]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [jobId, setJobId] = useState("");
  const [clips, setClips] = useState<AppClip[]>([]);
  const [open, setOpen] = useState("");

  const load = useCallback(async (first = false) => {
    try {
      const next = await call<Scan>("GET", `/scans/${encodeURIComponent(id)}`);
      setScan(next);
      if (first) {
        // The three hottest moments that have no clip yet start ticked.
        setPicked(new Set(next.moments.filter((m) => !next.made[String(m.n)]).slice(0, 3).map((m) => m.n)));
        const running = next.jobs.find((job) => job.status === "queued" || job.status === "running");
        if (running) setJobId(running.id);
      }
      setClips(await call<AppClip[]>("GET", "/clips"));
    } catch (reason) {
      setMissing((reason as Error).message);
    }
  }, [id]);

  useEffect(() => {
    void load(true);
    window.scrollTo(0, 0);
  }, [load]);

  const job = useJob(jobId, (end) => {
    if (end.status === "done") {
      toast.success(`${end.files.length} clip${end.files.length === 1 ? "" : "s"} made. They are below.`);
      setPicked(new Set());
      setCustom([]);
    } else {
      toast.error(end.problem || "The clips could not be made.");
    }
    setJobId("");
    void load();
  });

  if (missing) {
    return (
      <div className="app-empty">
        <b>This scan is not here</b>
        <p>{missing}</p>
        <button className="app-btn primary" onClick={close}>Back</button>
      </div>
    );
  }
  if (!scan) return <div className="app-card skeleton tall" aria-label="Loading" />;

  const toggle = (n: number) =>
    setPicked((before) => {
      const next = new Set(before);
      if (next.has(n)) next.delete(n);
      else next.add(n);
      return next;
    });
  const showMoment = (n: number) => {
    if (!picked.has(n)) toggle(n);
    document.getElementById(`moment-${n}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  function addCustom(event: FormEvent) {
    event.preventDefault();
    const start = seconds(from);
    const end = seconds(to);
    if (start === null || end === null) return toast.error("Write the times like 12:30 or 1:02:03.");
    if (end <= start) return toast.error("The end time must be after the start time.");
    if (end - start < 3) return toast.error("A clip must be at least 3 seconds long.");
    if (end - start > 180) return toast.error("A Short can be at most 3 minutes long.");
    if (end > scan!.duration + 0.5) return toast.error(`This video is only ${clock(scan!.duration)} long.`);
    setCustom((before) => [...before, `${clock(start)}-${clock(end)}`]);
    setFrom("");
    setTo("");
  }

  async function make() {
    try {
      const started = await call<Job>("POST", `/scans/${encodeURIComponent(id)}/make`, {
        picks: [...picked], custom,
      });
      setJobId(started.id);
    } catch (reason) {
      toast.error((reason as Error).message);
    }
  }

  async function rescan() {
    try {
      await call<Job>("POST", `/scans/${encodeURIComponent(id)}/rescan`);
      toast.success("Scanning again. Come back in a few minutes.");
      close();
    } catch (reason) {
      toast.error((reason as Error).message);
    }
  }

  const total = picked.size + custom.length;
  const madeFiles = new Set(Object.values(scan.made).flat());
  const made = clips.filter((clip) => madeFiles.has(clip.filename));
  const current = clips.find((clip) => clip.filename === open);
  const working = Boolean(jobId);

  return (
    <div className="moments">
      <button className="app-back" onClick={close}><ArrowLeft size={18} /> Create</button>

      <header className="scan-head app-card">
        <img src={mediaUrl(scan.poster)} alt="" />
        <div>
          <h1>{scan.title}</h1>
          <p className="meta">
            {[scan.channel, clock(scan.duration), scan.views ? `${Intl.NumberFormat("en", { notation: "compact" }).format(scan.views)} views` : ""]
              .filter(Boolean).join(", ")}
          </p>
          <ul className="signals">
            {SIGNALS.map(({ id: lane, label }) => {
              const signal = scan.signals[lane];
              return (
                <li key={lane} className={signal?.ok ? "ok" : ""}>
                  {signal?.ok ? <Check size={14} /> : <X size={14} />}
                  <b>{label}</b> {signal?.detail}
                </li>
              );
            })}
          </ul>
        </div>
      </header>

      <section className="app-card">
        <div className="app-sub">
          <h2>Heat across the video</h2>
          <small>Tap a numbered peak to see that moment</small>
        </div>
        <HeatGraph scan={scan} picked={picked} onPeak={showMoment} />
      </section>

      <section>
        <div className="app-sub">
          <h2>{scan.moments.length} moments, hottest first</h2>
          <button onClick={() => void rescan()}><RotateCw size={15} /> Scan again</button>
        </div>
        {scan.moments.length === 0 && (
          <p className="hint">No clear spikes were found. Mark your own moment below.</p>
        )}
        <ol className="moment-list">
          {scan.moments.map((moment) => {
            const on = picked.has(moment.n);
            const done = scan.made[String(moment.n)];
            return (
              <li key={moment.n} id={`moment-${moment.n}`} className={on ? "on" : ""}>
                <label>
                  <input type="checkbox" checked={on} disabled={working} onChange={() => toggle(moment.n)} />
                  <span className="pic">
                    <img src={mediaUrl(moment.frame)} alt="" loading="lazy" />
                    <i>{moment.n}</i>
                  </span>
                  <span className="what">
                    <span className="top">
                      <Stars count={moment.stars} />
                      <b>{clock(moment.start)} to {clock(moment.end)}</b>
                      <small>{Math.round(moment.end - moment.start)} s</small>
                      {done && <span className="made"><Check size={13} /> Clip made</span>}
                    </span>
                    <span className="why">{moment.reasons.map((reason) => <span key={reason}>{reason}</span>)}</span>
                    {moment.quote && <q>{moment.quote}</q>}
                  </span>
                </label>
              </li>
            );
          })}
        </ol>

        <form className="mark-own app-card" onSubmit={addCustom}>
          <b>Mark your own</b>
          <label>From <input value={from} onChange={(e) => setFrom(e.target.value)} placeholder="12:30" inputMode="numeric" /></label>
          <label>to <input value={to} onChange={(e) => setTo(e.target.value)} placeholder="13:10" inputMode="numeric" /></label>
          <button className="app-btn" disabled={!from || !to || working}><Plus size={17} /> Add moment</button>
          {custom.length > 0 && (
            <ul className="own">
              {custom.map((text) => (
                <li key={text}>
                  {text.replace("-", " to ")}
                  <button type="button" aria-label={`Remove ${text}`}
                    onClick={() => setCustom((before) => before.filter((item) => item !== text))}><X size={14} /></button>
                </li>
              ))}
            </ul>
          )}
        </form>
      </section>

      {(made.length > 0 || working) && (
        <section>
          <div className="app-sub"><h2>Clips from this video</h2></div>
          <div className="app-grid">
            {made.map((clip) => (
              <button key={clip.filename} className="app-clip" onClick={() => setOpen(clip.filename)}>
                <span className="pic">
                  <img src={mediaUrl(clip.thumb)} alt="" loading="lazy" />
                  <i className="time">{clock(clip.duration)}</i>
                </span>
                <b>{clip.title}</b>
              </button>
            ))}
            {working && <div className="app-card skeleton tall" aria-label="Making a clip" />}
          </div>
        </section>
      )}

      <div className="make-bar" aria-live="polite">
        {working ? (
          <div className="now">
            <div className="row"><b>{job?.stage || "Starting"}</b><span className="num">{job?.percent ?? 2}%</span></div>
            <div className="track"><i style={{ width: `${job?.percent ?? 2}%` }} /></div>
          </div>
        ) : (
          <>
            <span>{total ? `${total} picked` : "Tick the moments you want"}</span>
            <button className="app-btn primary" disabled={!total} onClick={() => void make()}>
              <Scissors size={18} /> Make {total || ""} clip{total === 1 ? "" : "s"}
            </button>
          </>
        )}
      </div>

      {current && (
        <ClipDetail key={current.filename} clip={current} youtube={youtube} close={() => setOpen("")} changed={() => load()} />
      )}
      {!made.length && !working && <p className="hint center"><Film size={14} /> Clips you make here also show in Clips.</p>}
    </div>
  );
}
