import { useEffect, useRef, useState, type CSSProperties, type FormEvent } from "react";

import { AlertTriangle, ArrowRight, Check, ChevronLeft, ChevronRight, ClipboardPaste, Clock, Flame, Loader2, RotateCw, Upload } from "lucide-react";
import toast from "react-hot-toast";
import { call, clock, flavor, FLAVORS, mediaUrl, sendVideo, type Act, type AppClip, type Home, type Job, type QueueStatus, type ScanSummary } from "./api";
import { useJob } from "./MomentsView";

const STATUS: Record<QueueStatus, string> = {
  waiting: "Waiting", working: "Working", done: "Done", failed: "Failed", expired: "Skipped",
};

function Mark({ status }: { status: QueueStatus }) {
  return (
    <span className={`mark ${status}`}>
      {status === "done" ? <Check size={17} />
        : status === "working" ? <Loader2 className="spin" size={17} />
        : status === "failed" ? <AlertTriangle size={16} />
        : <Clock size={16} />}
    </span>
  );
}

interface Props {
  home: Home | null;
  act: Act;
  shared: string;
  clearShared: () => void;
  openClips: () => void;
  openSettings: () => void;
  openScan: (id: string) => void;
}

const SCAN_JOB = "scan-job";

export default function HomeTab({ home, act, shared, clearShared, openClips, openSettings, openScan }: Props) {
  const [url, setUrl] = useState("");
  const [adding, setAdding] = useState(false);
  const [sent, setSent] = useState<number | null>(null);
  const [scans, setScans] = useState<ScanSummary[]>([]);
  const [scanJob, setScanJob] = useState(() => localStorage.getItem(SCAN_JOB) || "");
  const picker = useRef<HTMLInputElement>(null);
  const [clips, setClips] = useState<AppClip[]>([]);
  const [pick, setPick] = useState(0);
  const made = home?.counts.clips;
  useEffect(() => {
    call<AppClip[]>("GET", "/clips").then((all) => {
      setClips(all.slice(0, 7));
      setPick(Math.floor((Math.min(7, all.length) - 1) / 2) || 0);
    }, () => undefined);
  }, [made]);

  const loadScans = async () => {
    try {
      const answer = await call<{ scans: ScanSummary[]; running: Job[] }>("GET", "/scans");
      setScans(answer.scans);
      if (!localStorage.getItem(SCAN_JOB) && answer.running[0]) follow(answer.running[0].id);
    } catch {
      /* the list is a nicety */
    }
  };
  useEffect(() => {
    void loadScans();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function follow(id: string) {
    if (id) localStorage.setItem(SCAN_JOB, id);
    else localStorage.removeItem(SCAN_JOB);
    setScanJob(id);
  }
  const scanning = useJob(scanJob, (end) => {
    follow("");
    if (end.status === "done" && end.scan) {
      toast.success("The moments are ready.");
      openScan(end.scan);
    } else if (end.problem) {
      toast.error(end.problem);
    }
    void loadScans();
  });

  async function scan() {
    setAdding(true);
    try {
      const started = await call<Job>("POST", "/scans", { url: url.trim() });
      follow(started.id);
      setUrl("");
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setAdding(false);
    }
  }

  useEffect(() => {
    if (!shared) return;
    setUrl(shared);
    clearShared();
  }, [shared, clearShared]);

  async function add(event: FormEvent) {
    event.preventDefault();
    setAdding(true);
    if (await act(() => call("POST", "/links", { url }), "Added. Your clips are on the way.")) setUrl("");
    setAdding(false);
  }

  async function paste() {
    try {
      setUrl((await navigator.clipboard.readText()).trim());
    } catch {
      toast("Press and hold in the box to paste.");
    }
  }

  async function send(file: File | undefined) {
    if (!file) return;
    setSent(0);
    await act(() => sendVideo(file, setSent), "Video sent. Your clips are on the way.");
    setSent(null);
    if (picker.current) picker.current.value = "";
  }

  const working = home?.running;
  const waiting = home?.queue.some((item) => item.status === "waiting");

  const chosen = clips[pick];
  const colour = chosen ? flavor(chosen.filename) : FLAVORS[0];
  const step = (by: number) => setPick((at) => (clips.length ? (at + by + clips.length) % clips.length : 0));

  return (
    <>
      <section className="hero" style={{ "--hero": colour.bg, "--hero-ink": colour.ink } as CSSProperties}
        onKeyDown={(e) => {
          if ((e.target as HTMLElement).tagName === "INPUT") return;
          if (e.key === "ArrowLeft") step(-1);
          if (e.key === "ArrowRight") step(1);
        }}>
        <p className="micro">Paste a link · we find the best bits · you post</p>

        <div className="fan" aria-label="Your latest clips">
          {clips.length ? clips.map((clip, i) => {
            const off = i - pick;
            const far = Math.abs(off);
            return (
              <button key={clip.filename} className={`fan-card${off === 0 ? " on" : ""}`}
                aria-label={off === 0 ? `Open your clips: ${clip.title}` : `Show ${clip.title}`}
                style={{
                  "--off": off, "--far": far, zIndex: 20 - far,
                  "--flavor": flavor(clip.filename).bg,
                } as CSSProperties}
                onClick={() => (off === 0 ? openClips() : setPick(i))}>
                <img src={mediaUrl(clip.thumb)} alt="" loading="lazy" draggable={false} />
              </button>
            );
          }) : ["Your", "clips", "land", "here"].map((word, i) => (
            <span key={word} className="fan-card empty" style={{
              "--off": i - 1.5, "--far": Math.abs(i - 1.5), "--flavor": FLAVORS[i + 1].bg,
            } as CSSProperties}>{word}</span>
          ))}
        </div>

        <div className="hero-name">
          {clips.length > 1 && <button className="round" aria-label="Previous clip" onClick={() => step(-1)}><ChevronLeft size={20} /></button>}
          <h1>{chosen ? chosen.title : <>Paste it. Clip it. Post it.</>}</h1>
          {clips.length > 1 && <button className="round" aria-label="Next clip" onClick={() => step(1)}><ChevronRight size={20} /></button>}
        </div>
        {chosen && <span className="big-num" aria-hidden="true">{String(pick + 1).padStart(2, "0")}</span>}

        <form className="hero-form" onSubmit={add}>
          <label htmlFor="link" className="sr-only">Video link</label>
          <div className="paste-bar">
            <input id="link" value={url} onChange={(e) => setUrl(e.target.value)} inputMode="url" autoCapitalize="none"
              autoCorrect="off" autoComplete="off" placeholder="Paste a YouTube link" />
            <button type="button" className="paste" onClick={() => void paste()} aria-label="Paste a link"><ClipboardPaste size={19} /></button>
            <button className="app-btn primary" disabled={adding || url.trim().length < 5}>
              Make clips {adding ? <Loader2 className="spin" size={18} /> : <ArrowRight size={18} />}
            </button>
          </div>
          <div className="hero-more">
            <button type="button" className="app-btn ghost" disabled={adding || url.trim().length < 5 || Boolean(scanJob)}
              onClick={() => void scan()}>
              <Flame size={18} /> Pick the moments
            </button>
            <button type="button" className="upload-link" disabled={sent !== null} onClick={() => picker.current?.click()}>
              <Upload size={16} /> {sent === null ? "Or upload a video" : `Sending ${Math.round(sent * 100)}%`}
              {sent !== null && <i className="fill" style={{ width: `${sent * 100}%` }} />}
            </button>
          </div>
          <input ref={picker} type="file" accept="video/*,.mkv" hidden onChange={(e) => void send(e.target.files?.[0])} />
        </form>
        <p className="micro low">Uploads stay private · only clip videos you own or may use</p>
      </section>

      <div className="paper-zone">
      {home && !home.youtube && (
        <button className="app-note" onClick={openSettings}>
          <AlertTriangle size={19} />
          <span><b>YouTube is not connected</b>Clips are made and saved, but not uploaded.</span>
          <ArrowRight size={17} />
        </button>
      )}

      {scanJob && (
        <section className="app-card now" aria-live="polite">
          <div className="row">
            <b><Flame size={16} /> {scanning?.stage || "Starting the scan"}</b>
            <span className="num">{scanning?.percent ?? 2}%</span>
          </div>
          <div className="track"><i style={{ width: `${scanning?.percent ?? 2}%` }} /></div>
          <p>Finding the hottest moments. A long stream takes a while: you can leave this page.</p>
        </section>
      )}

      {scans.length > 0 && (
        <section>
          <div className="app-sub"><h2>Pick moments again</h2></div>
          <ul className="app-list">
            {scans.slice(0, 6).map((item) => (
              <li key={item.id}>
                <span className="mark done"><Flame size={16} /></span>
                <div>
                  <b>{item.title}</b>
                  <small>
                    {clock(item.duration)}, {item.moments} moments{item.made ? `, ${item.made} made` : ""}
                  </small>
                </div>
                <button className="link" onClick={() => openScan(item.id)}>Open</button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {working && (
        <section className="app-card now" aria-live="polite">
          <div className="row">
            <b>{home.progress.stage || "Starting"}</b>
            <span className="num">{home.progress.percent ?? 0}%</span>
          </div>
          <div className="track"><i style={{ width: `${home.progress.percent ?? 2}%` }} /></div>
          {home.progress.title && <p>{home.progress.title}</p>}
        </section>
      )}

      {home && home.queue.length > 0 && (
        <section>
          <div className="app-sub">
            <h2>Your videos</h2>
            {waiting && !working && (
              <button onClick={() => void act(() => call("POST", "/retry"), "Trying again.")}>
                <RotateCw size={15} /> Try again
              </button>
            )}
          </div>
          <ul className="app-list">
            {home.queue.map((item) => (
              <li key={item.id}>
                <Mark status={item.status} />
                <div>
                  <b>{item.title}</b>
                  <small>{item.problem || STATUS[item.status]}</small>
                </div>
                {item.status === "done" && <button className="link" onClick={openClips}>View clips</button>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {home ? (
        <section className="app-stats">
          <div><b>{home.counts.clips}</b><span>clips saved</span></div>
          <div><b>{home.uploads_today}<small>/{home.daily_limit}</small></b><span>uploads today</span></div>
          <div><b>{home.counts.waiting}</b><span>waiting to upload</span></div>
        </section>
      ) : (
        <div className="app-card skeleton" aria-label="Loading" />
      )}
      </div>
    </>
  );
}
