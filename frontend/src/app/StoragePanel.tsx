import { useCallback, useEffect, useState } from "react";
import toast from "react-hot-toast";
import { CircleAlert, Loader2, Trash2 } from "lucide-react";
import { call, mediaUrl, type Storage } from "./api";

function bytes(size: number): string {
  if (size >= 1e9) return `${(size / 1e9).toFixed(1)} GB`;
  if (size >= 1e6) return `${Math.round(size / 1e6)} MB`;
  if (size >= 1e3) return `${Math.round(size / 1e3)} KB`;
  return `${size} B`;
}

const day = (seconds: number) =>
  new Date(seconds * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** What Shorts Studio keeps on this PC, and a way to delete old videos, clips and temporary files. */
export default function StoragePanel() {
  const [data, setData] = useState<Storage | null>(null);
  const [problem, setProblem] = useState("");
  const [originals, setOriginals] = useState<Set<string>>(new Set());
  const [clips, setClips] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState<"" | "temp" | "delete">("");

  const load = useCallback(() => {
    call<Storage>("GET", "/storage")
      .then((next) => {
        setData(next);
        setProblem("");
      })
      .catch((reason: Error) => setProblem(reason.message));
  }, []);
  useEffect(load, [load]);

  if (problem) return <p className="app-error">{problem}</p>;
  if (!data) return <p className="hint"><Loader2 className="spin" size={16} /> Measuring…</p>;

  const videoBytes = data.originals.reduce((sum, item) => sum + item.bytes, 0);
  const clipBytes = data.clips.reduce((sum, item) => sum + item.bytes, 0);
  const used = videoBytes + clipBytes + data.temp;
  const pickedVideos = data.originals.filter((item) => originals.has(item.id));
  const pickedClips = data.clips.filter((item) => clips.has(item.filename));
  const pickedBytes = [...pickedVideos, ...pickedClips].reduce((sum, item) => sum + item.bytes, 0);
  const count = pickedVideos.length + pickedClips.length;
  const losesEdits = pickedVideos.some((item) => item.clips > 0);
  const unused = data.originals.filter((item) => item.clips === 0 && !item.recent);
  const uploaded = data.clips.filter((item) => item.uploaded);

  const flip = (set: Set<string>, key: string) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  };

  async function clean(body: { temp?: boolean; originals?: string[]; clips?: string[] }, kind: "temp" | "delete") {
    setBusy(kind);
    try {
      const result = await call<{ freed: number; failed: string[] }>("POST", "/storage/clean", body);
      if (result.failed.length) {
        toast.error(`Freed ${bytes(result.freed)}. ${result.failed.length} could not be deleted because they are in use. Try again later.`,
          { duration: 7000 });
      } else {
        toast.success(`Freed ${bytes(result.freed)}.`);
      }
      setOriginals(new Set());
      setClips(new Set());
      setConfirm(false);
      load();
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }

  const share = (size: number) => `${used ? Math.max(size ? 1.5 : 0, (size / used) * 100) : 0}%`;

  return (
    <div className="storage">
      <div className="storage-sum">
        <b className="storage-total">{bytes(used)}</b>
        <span>used by Shorts Studio · {bytes(data.free)} free on this PC</span>
      </div>
      <div className="storage-bar" aria-hidden="true">
        <i className="v" style={{ width: share(videoBytes) }} />
        <i className="c" style={{ width: share(clipBytes) }} />
        <i className="t" style={{ width: share(data.temp) }} />
      </div>
      <ul className="storage-key">
        <li><i className="v" /> Original videos <b>{bytes(videoBytes)}</b></li>
        <li><i className="c" /> Clips <b>{bytes(clipBytes)}</b></li>
        <li><i className="t" /> Temporary files <b>{bytes(data.temp)}</b></li>
      </ul>

      <div className="storage-quick">
        <button className="app-btn ghost" disabled={Boolean(busy) || data.temp === 0}
          onClick={() => void clean({ temp: true }, "temp")}>
          {busy === "temp" ? <><Loader2 className="spin" size={16} /> Clearing</> : <>Clear temporary files</>}
        </button>
        <button className="app-btn ghost" disabled={!unused.length}
          onClick={() => setOriginals(new Set(unused.map((item) => item.id)))}>
          Pick videos no clip uses ({unused.length})
        </button>
        <button className="app-btn ghost" disabled={!uploaded.length}
          onClick={() => setClips(new Set(uploaded.map((item) => item.filename)))}>
          Pick clips already on YouTube ({uploaded.length})
        </button>
      </div>
      <p className="hint">Temporary files are preview pictures the app makes again when it needs them.</p>

      {data.busy && (
        <p className="storage-note"><CircleAlert size={16} /> Shorts Studio is making clips right now. Delete videos when it has finished.</p>
      )}

      <h3>Original videos <small>{data.originals.length}</small></h3>
      {data.originals.length === 0 && <p className="hint">No original videos are kept.</p>}
      <ul className="storage-list">
        {data.originals.map((item) => (
          <li key={item.id}>
            <label>
              <input type="checkbox" checked={originals.has(item.id)} disabled={item.recent}
                onChange={() => setOriginals(flip(originals, item.id))} />
              <span className="what">
                <b>{item.title}</b>
                <small>{item.recent ? "In use right now" : item.clips ? `${item.clips} clip${item.clips > 1 ? "s" : ""} made from it` : "No clips use it"} · {day(item.modified)}</small>
              </span>
              <span className="size">{bytes(item.bytes)}</span>
            </label>
          </li>
        ))}
      </ul>

      <h3>Clips <small>{data.clips.length}</small></h3>
      {data.clips.length === 0 && <p className="hint">No clips are saved.</p>}
      <ul className="storage-list">
        {data.clips.map((item) => (
          <li key={item.filename}>
            <label>
              <input type="checkbox" checked={clips.has(item.filename)} onChange={() => setClips(flip(clips, item.filename))} />
              <img src={mediaUrl(item.thumb)} alt="" loading="lazy" />
              <span className="what">
                <b>{item.title}</b>
                <small>{item.uploaded ? "On YouTube" : "Only on this PC"} · {day(item.modified)}</small>
              </span>
              <span className="size">{bytes(item.bytes)}</span>
            </label>
          </li>
        ))}
      </ul>

      {count > 0 && (
        <div className="storage-go" role="region" aria-label="Delete selected">
          {!confirm ? (
            <>
              <span><b>{count} selected</b> · frees {bytes(pickedBytes)}</span>
              <button className="app-btn ghost" onClick={() => { setOriginals(new Set()); setClips(new Set()); }}>Clear</button>
              <button className="app-btn danger" disabled={data.busy && pickedVideos.length > 0} onClick={() => setConfirm(true)}>
                <Trash2 size={16} /> Delete
              </button>
            </>
          ) : (
            <>
              <p>
                <b>Delete {count} for good?</b> This can't be undone.
                {losesEdits && " Clips made from these videos stay, but you can't edit them or make clean covers any more."}
                {pickedClips.some((item) => item.uploaded) && " Clips on YouTube stay there; change them in YouTube Studio."}
              </p>
              <button className="app-btn ghost" disabled={busy === "delete"} onClick={() => setConfirm(false)}>Cancel</button>
              <button className="app-btn danger" disabled={busy === "delete"}
                onClick={() => void clean({ originals: pickedVideos.map((i) => i.id), clips: pickedClips.map((i) => i.filename) }, "delete")}>
                {busy === "delete" ? <><Loader2 className="spin" size={16} /> Deleting</> : <>Delete {bytes(pickedBytes)}</>}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
