import { useEffect, useRef, useState, type FormEvent } from "react";
import { AlertTriangle, ArrowRight, Check, CircleCheck, ClipboardPaste, Clock, Flame, Loader2, RotateCw, Sparkles, Upload } from "lucide-react";
import toast from "react-hot-toast";
import { call, clock, sendVideo, type Act, type Home, type Job, type QueueStatus, type ScanSummary } from "./api";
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

  return (
    <>
      <section className="hero">
        <p className="badge"><Sparkles size={14} /> Free, runs on your PC, uploads stay private</p>
        <h1>Paste it. Clip it.<br /><span className="glow">Post it.</span></h1>
        <p className="lead">
          Have a long video? Shorts Studio finds the best moments, adds captions and sends them to YouTube
          as <em>private Shorts</em> for you to check.
        </p>

        <form className="hero-form" onSubmit={add}>
          <label htmlFor="link" className="sr-only">Video link</label>
          <div className="field">
            <input id="link" value={url} onChange={(e) => setUrl(e.target.value)} inputMode="url" autoCapitalize="none"
              autoCorrect="off" autoComplete="off" placeholder="Paste a YouTube link" />
            <button type="button" onClick={() => void paste()} aria-label="Paste a link"><ClipboardPaste size={19} /></button>
          </div>
          <div className="hero-buttons">
            <button className="app-btn primary" disabled={adding || url.trim().length < 5}>
              Make clips {adding ? <Loader2 className="spin" size={18} /> : <ArrowRight size={18} />}
            </button>
            <button type="button" className="app-btn ghost" disabled={adding || url.trim().length < 5 || Boolean(scanJob)}
              onClick={() => void scan()}>
              <Flame size={18} /> Pick the moments
            </button>
          </div>
          <button type="button" className="upload-link" disabled={sent !== null} onClick={() => picker.current?.click()}>
            <Upload size={16} /> {sent === null ? "Or upload a video from this device" : `Sending ${Math.round(sent * 100)}%`}
            {sent !== null && <i className="fill" style={{ width: `${sent * 100}%` }} />}
          </button>
          <input ref={picker} type="file" accept="video/*,.mkv" hidden onChange={(e) => void send(e.target.files?.[0])} />
        </form>

        <ul className="checks">
          <li><CircleCheck size={15} /> Free to use</li>
          <li><CircleCheck size={15} /> No account needed</li>
          <li><CircleCheck size={15} /> You choose what goes public</li>
        </ul>
        <p className="hint">Only use videos you own or have permission to clip.</p>
      </section>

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
    </>
  );
}
