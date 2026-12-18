import { useCallback, useEffect, useState, type CSSProperties, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import toast from "react-hot-toast";
import { ArrowLeft, Copy, Download, ExternalLink, Film, Globe, HardDrive, Image as ImageIcon, Loader2, Lock, Plus, Scissors, Trash2 } from "lucide-react";
import ClipEditor from "./ClipEditor";
import CoverMaker from "./CoverMaker";
import PostCheck from "./PostCheck";
import { call, flavor, mediaUrl, type AppClip, type CheckResult, type ClipState, type Home } from "./api";

const LABEL: Record<ClipState, string> = {
  ready: "Not uploaded", private: "Private", unlisted: "Unlisted", public: "Public",
  check: "Check YouTube", failed: "Upload failed",
};
const FILTERS: { id: string; label: string; test: (clip: AppClip) => boolean }[] = [
  { id: "all", label: "All", test: () => true },
  { id: "review", label: "To review", test: (clip) => clip.state !== "public" },
  { id: "public", label: "Public", test: (clip) => clip.state === "public" },
];

function clock(seconds: number | null): string {
  if (seconds == null) return "";
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/** A card leans toward the pointer, like picking it up. */
function tilt(event: PointerEvent<HTMLElement>) {
  if (event.pointerType !== "mouse") return;
  const box = event.currentTarget.getBoundingClientRect();
  const x = (event.clientX - box.left) / box.width - 0.5;
  const y = (event.clientY - box.top) / box.height - 0.5;
  event.currentTarget.style.setProperty("--ry", `${x * 14}deg`);
  event.currentTarget.style.setProperty("--rx", `${-y * 12}deg`);
}
function untilt(event: PointerEvent<HTMLElement>) {
  event.currentTarget.style.setProperty("--ry", "0deg");
  event.currentTarget.style.setProperty("--rx", "0deg");
}

export default function ClipsTab({ home, openHome, openStorage }: { home: Home | null; openHome: () => void; openStorage: () => void }) {
  const [clips, setClips] = useState<AppClip[] | null>(null);
  const [filter, setFilter] = useState(FILTERS[0]);
  const [open, setOpen] = useState("");
  const count = home?.counts.clips;
  const uploaded = home?.counts.uploaded;

  const load = useCallback(async () => {
    try {
      setClips(await call<AppClip[]>("GET", "/clips"));
    } catch (reason) {
      toast.error((reason as Error).message);
      setClips((before) => before ?? []);
    }
  }, []);
  // A new clip or a finished upload changes these counts.
  useEffect(() => {
    void load();
  }, [load, count, uploaded]);

  const shown = clips?.filter(filter.test) ?? [];
  const current = clips?.find((clip) => clip.filename === open);

  return (
    <>
      <header className="app-head big">
        <h1>Your<br />clips</h1>
        <p className="micro">Tap a card to watch it, edit it and choose who can see it.</p>
      </header>
      <div className="app-filter" role="group" aria-label="Show">
        {FILTERS.map((item) => (
          <button key={item.id} className={filter === item ? "on" : ""} aria-pressed={filter === item}
            onClick={() => setFilter(item)}>
            {item.label} <span>{clips?.filter(item.test).length}</span>
          </button>
        ))}
        <button className="free-space" onClick={openStorage}><HardDrive size={16} /> Free up space</button>
      </div>

      {clips === null ? (
        <div className="app-grid">{[1, 2, 3, 4].map((n) => <div key={n} className="app-card skeleton tall" />)}</div>
      ) : shown.length === 0 ? (
        <div className="app-empty">
          <Film size={28} />
          <b>{clips.length ? "Nothing here" : "No clips yet"}</b>
          <p>{clips.length ? "Try another filter." : "Add a video and the clips appear here."}</p>
          {!clips.length && <button className="app-btn primary" onClick={openHome}>Create Shorts</button>}
        </div>
      ) : (
        <div className="app-grid">
          {shown.map((clip) => (
            <button key={clip.filename} className="app-clip" onClick={() => setOpen(clip.filename)}
              style={{ "--flavor": flavor(clip.filename).bg, "--fink": flavor(clip.filename).ink } as CSSProperties}
              onPointerMove={tilt} onPointerLeave={untilt}>
              <b className="name">{clip.title}</b>
              <span className="pic">
                <img src={mediaUrl(clip.thumb)} alt="" loading="lazy" />
                <i className="time">{clock(clip.duration)}</i>
              </span>
              <span className="foot">
                <i className={`state ${clip.state}`}>{LABEL[clip.state]}</i>
                <span className="plus" aria-hidden="true"><Plus size={16} /></span>
              </span>
            </button>
          ))}
        </div>
      )}

      {current && (
        <Detail key={current.filename} clip={current} youtube={home?.youtube?.name} close={() => setOpen("")} openOther={setOpen}
          changed={load} />
      )}
    </>
  );
}

interface DetailProps {
  clip: AppClip;
  youtube?: string;
  close: () => void;
  changed: () => Promise<void>;
  /** Opens another clip, such as the new version the editor just made. */
  openOther?: (filename: string) => void;
}

const back = () => window.history.back();

function Detail({ clip, youtube, close, changed, openOther }: DetailProps) {
  const [editing, setEditing] = useState(false);
  const [covering, setCovering] = useState(false);
  const [title, setTitle] = useState(clip.title);
  const [description, setDescription] = useState(clip.description);
  const [busy, setBusy] = useState("");
  const [confirm, setConfirm] = useState<"public" | "delete" | "">("");
  const [check, setCheck] = useState<CheckResult | null>(null);
  const uploaded = ["private", "unlisted", "public"].includes(clip.state);
  const edited = title !== clip.title || description !== clip.description;
  const path = `/clips/${encodeURIComponent(clip.filename)}`;

  useEffect(() => {
    // The phone's back button closes the clip instead of leaving the app.
    window.history.pushState({ clip: true }, "");
    window.closeTop = () => {
      back();
      return true;
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") back();
    };
    window.addEventListener("popstate", close);
    window.addEventListener("keydown", key);
    document.body.style.overflow = "hidden";
    return () => {
      window.closeTop = undefined;
      window.removeEventListener("popstate", close);
      window.removeEventListener("keydown", key);
      document.body.style.overflow = "";
    };
    // Once per opened clip: the parent passes a new `close` on every refresh.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function act(name: string, work: () => Promise<unknown>, done: string) {
    setBusy(name);
    setConfirm("");
    try {
      await work();
      toast.success(done);
      if (name === "delete") back();
      await changed();
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }
  const publish = (privacy: "public" | "private") =>
    void act(privacy, () => call("POST", `${path}/publish`, { title, description, privacy }),
      privacy === "public" ? "Your Short is public." : "Saved as private on YouTube.");
  const copy = () =>
    navigator.clipboard.writeText(`${title}\n\n${description}`).then(
      () => toast.success("Text copied."), () => toast.error("Could not copy the text."));

  const locked = Boolean(busy) || !youtube || !title.trim();

  return createPortal(
    <div className="app-sheet" role="dialog" aria-modal="true" aria-label={clip.title}>
      <div className="app-sheet-bar">
        <button onClick={back}><ArrowLeft size={20} /> Clips</button>
        <i className={`state ${clip.state}`}>{LABEL[clip.state]}</i>
      </div>
      <div className="app-sheet-body">
        <video src={mediaUrl(clip.video)} poster={mediaUrl(clip.thumb)} controls playsInline loop />
        <div className="info">
          {clip.problem && <p className="app-error">{clip.problem}</p>}
          <label>
            <span>Title <span className="num">{title.length}/100</span></span>
            <textarea rows={2} maxLength={100} value={title} disabled={uploaded} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label>
            Description and hashtags
            <textarea rows={6} maxLength={5000} value={description} disabled={uploaded}
              onChange={(e) => setDescription(e.target.value)} />
          </label>
          {clip.tags.length > 0 && <p className="tags">{clip.tags.map((tag) => <span key={tag}>{tag}</span>)}</p>}
          {uploaded && <p className="hint">This clip is on YouTube. Change its text in YouTube Studio.</p>}

          {clip.state !== "public" && (
            <PostCheck filename={clip.filename} title={title} description={description} canWrite={!uploaded}
              setDescription={setDescription} openEdit={() => setEditing(true)} openCover={() => setCovering(true)}
              onResult={setCheck} />
          )}

          {confirm === "public" && (
            <div className="app-confirm">
              {check?.summary.stops ? (
                <p><b>Fix {check.summary.stops === 1 ? "this" : "these"} first</b>
                  {check.items.filter((i) => i.level === "stop").map((i) => i.title).join(". ")}.</p>
              ) : (
                <p>
                  <b>Make this Short public{youtube ? ` on ${youtube}` : ""}?</b>
                  Everyone can watch it.
                  {check?.summary.warns ? ` ${check.summary.warns} thing${check.summary.warns > 1 ? "s" : ""} in Before you post still need a look.` : ""}
                </p>
              )}
              <button className="app-btn" onClick={() => setConfirm("")}>Cancel</button>
              {!check?.summary.stops && (
                <button className="app-btn primary" onClick={() => publish("public")}>
                  {check?.summary.warns ? "Make public anyway" : "Make public"}
                </button>
              )}
            </div>
          )}
          {confirm === "delete" && (
            <div className="app-confirm">
              <p><b>Delete this clip?</b>It is removed from the app. A copy on YouTube stays there.</p>
              <button className="app-btn" onClick={() => setConfirm("")}>Cancel</button>
              <button className="app-btn danger"
                onClick={() => void act("delete", () => call("DELETE", path), "Clip deleted.")}>Delete</button>
            </div>
          )}
          {!confirm && (
            <div className="app-actions">
              <div className="make-row">
                <button className="app-btn edit-clip" disabled={Boolean(busy)} onClick={() => setEditing(true)}>
                  <Scissors size={18} /> Edit clip
                </button>
                <button className="app-btn edit-clip" disabled={Boolean(busy)} onClick={() => setCovering(true)}>
                  <ImageIcon size={18} /> Make cover
                </button>
              </div>
              {clip.state !== "public" && (
                <button className="app-btn primary" disabled={locked} onClick={() => setConfirm("public")}>
                  {busy === "public" ? <><Loader2 className="spin" size={18} /> Publishing…</> : <><Globe size={18} /> Make public</>}
                </button>
              )}
              {(clip.state === "public" || !uploaded) && (
                <button className="app-btn" disabled={locked} onClick={() => publish("private")}>
                  {busy === "private" ? <Loader2 className="spin" size={18} /> : <Lock size={18} />}
                  {uploaded ? "Make private" : "Upload as private"}
                </button>
              )}
              {!uploaded && edited && (
                <button className="app-btn" disabled={Boolean(busy) || !title.trim()}
                  onClick={() => void act("save", () => call("POST", `${path}/text`, { title, description }), "Saved.")}>
                  Save text
                </button>
              )}
              {!youtube && <p className="hint">Connect YouTube to upload this clip.</p>}
              <div className="small">
                {clip.youtube_url && (
                  <a href={clip.youtube_url} target="_blank" rel="noreferrer"><ExternalLink size={16} /> YouTube</a>
                )}
                <a href={mediaUrl(clip.video)} download={clip.filename} target="_blank" rel="noreferrer">
                  <Download size={16} /> Download
                </a>
                <button onClick={() => void copy()}><Copy size={16} /> Copy text</button>
                <button className="red" disabled={Boolean(busy)} onClick={() => setConfirm("delete")}>
                  <Trash2 size={16} /> Delete
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
      {covering && (
        <CoverMaker filename={clip.filename} title={clip.title} uploaded={uploaded} close={() => setCovering(false)} />
      )}
      {editing && (
        <ClipEditor filename={clip.filename} close={() => setEditing(false)}
          exported={(file) => {
            setEditing(false);
            void changed().then(() => openOther?.(file));
          }} />
      )}
    </div>,
    document.body,
  );
}

export { Detail as ClipDetail };
