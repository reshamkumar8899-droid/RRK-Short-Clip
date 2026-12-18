import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import toast from "react-hot-toast";
import { ArrowLeft, Check, Download, Loader2, RotateCcw, Save, Send } from "lucide-react";
import { call, clock, mediaUrl, type CoverOpen, type CoverSpec } from "./api";

type Tab = "text" | "style" | "picture" | "emoji";
const TABS: { id: Tab; label: string }[] = [
  { id: "text", label: "Headline" }, { id: "style", label: "Style" },
  { id: "picture", label: "Picture" }, { id: "emoji", label: "Emoji" },
];
const PLACES: { id: CoverSpec["place"]; label: string }[] = [
  { id: "top", label: "Top" }, { id: "middle", label: "Middle" }, { id: "bottom", label: "Bottom" },
];

function useDebounced<T>(value: T, ms: number): T {
  const [late, setLate] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setLate(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return late;
}

interface Props {
  filename: string;
  title: string;
  uploaded: boolean;
  close: () => void;
}

/** Design the picture YouTube shows for a clip: a moment, a big headline, a style and an emoji. */
export default function CoverMaker({ filename, title, uploaded, close }: Props) {
  const path = `/clips/${encodeURIComponent(filename)}/cover`;
  const [opened, setOpened] = useState<CoverOpen | null>(null);
  const [spec, setSpec] = useState<CoverSpec | null>(null);
  const [savedSpec, setSavedSpec] = useState("");
  const [problem, setProblem] = useState("");
  const [tab, setTab] = useState<Tab>("text");
  const [shown, setShown] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "send" | "remove">("");
  const strip = useRef<HTMLDivElement>(null);

  useEffect(() => {
    call<CoverOpen>("GET", path)
      .then((data) => {
        setOpened(data);
        setSpec(data.cover);
        if (data.saved) setSavedSpec(JSON.stringify(data.cover));
      })
      .catch((reason: Error) => setProblem(reason.message));
  }, [path]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && close();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close]);

  const late = useDebounced(spec, 350);
  const imageFor = (cover: CoverSpec, width: number) =>
    opened ? mediaUrl(`${opened.image}?key=${opened.key}&w=${width}&spec=${encodeURIComponent(JSON.stringify(cover))}`) : "";
  const wanted = late ? imageFor(late, 540) : "";
  const loading = Boolean(wanted) && wanted !== shown;
  const changed = spec ? JSON.stringify(spec) !== savedSpec : false;

  // The style cards show the real cover in each style, at the moment picked now.
  const styleKey = late ? JSON.stringify({ ...late, style: "" }) : "";
  const styleCards = useMemo(() => {
    if (!late || !opened) return [];
    return opened.styles.map((item) => ({ ...item, src: imageFor({ ...late, style: item.id }, 180) }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [styleKey, opened]);

  if (problem) {
    return createPortal(
      <div className="app-sheet editor cover-maker" role="dialog" aria-modal="true" aria-label="Make a cover">
        <div className="app-sheet-bar"><button onClick={close}><ArrowLeft size={20} /> Back</button></div>
        <div className="app-sheet-body"><p className="app-error">{problem}</p></div>
      </div>, document.body);
  }
  if (!opened || !spec) {
    return createPortal(
      <div className="app-sheet editor cover-maker" role="dialog" aria-modal="true" aria-label="Make a cover">
        <div className="app-sheet-bar"><button onClick={close}><ArrowLeft size={20} /> Back</button></div>
        <p className="hint center"><Loader2 className="spin" size={18} /> Opening the cover maker…</p>
      </div>, document.body);
  }

  const set = (part: Partial<CoverSpec>) => setSpec((old) => old && { ...old, ...part });
  const words = spec.text.split(/\s+/).filter(Boolean);

  async function save() {
    if (!spec) return;
    setBusy("save");
    try {
      const view = await call<{ saved: boolean; file_url: string }>("POST", path, { cover: spec });
      setOpened((old) => old && { ...old, ...view });
      setSavedSpec(JSON.stringify(spec));
      toast.success(uploaded ? "Cover saved. Send it to YouTube to show it there." : "Cover saved. It goes up with the clip.");
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function send() {
    setBusy("send");
    try {
      if (changed) await save();
      const reply = await call<{ message: string }>("POST", `${path}/youtube`);
      toast.success(reply.message);
    } catch (reason) {
      toast.error((reason as Error).message, { duration: 8000 });
    } finally {
      setBusy("");
    }
  }

  async function remove() {
    setBusy("remove");
    try {
      await call("DELETE", path);
      setOpened((old) => old && { ...old, saved: false, file_url: "" });
      setSavedSpec("");
      toast.success("Cover removed. Uploads use a frame from the middle of the clip again.");
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }

  const pickMoment = (clientX: number) => {
    const rect = strip.current!.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    set({ at: Math.round(x * Math.max(0, opened.duration - 0.05) * 100) / 100 });
  };

  return createPortal(
    <div className="app-sheet editor cover-maker" role="dialog" aria-modal="true" aria-label={`Make a cover for ${title}`}>
      <div className="app-sheet-bar">
        <button onClick={close}><ArrowLeft size={20} /> Back</button>
        <span className="saved" aria-live="polite">
          {opened.saved && !changed ? <><Check size={14} /> Cover saved</> : changed && opened.saved ? "Changes not saved" : "Not saved yet"}
        </span>
        {opened.saved && !changed && (
          <a className="app-btn ghost export" href={mediaUrl(opened.file_url)} download><Download size={17} /> Download</a>
        )}
        <button className="app-btn primary export" disabled={Boolean(busy) || (!changed && opened.saved)} onClick={() => void save()}>
          {busy === "save" ? <><Loader2 className="spin" size={17} /> Saving</> : <><Save size={17} /> Save cover</>}
        </button>
      </div>

      <div className="editor-body">
        <div className="editor-stage-wrap">
          <div className="editor-stage cover-stage">
            {shown && <img className="base" src={shown} alt="Cover preview" draggable={false} />}
            {wanted && wanted !== shown && (
              <img className="next" src={wanted} alt="" onLoad={() => setShown(wanted)} onError={() => setShown(wanted)} />
            )}
            {loading && <span className="drawing"><Loader2 className="spin" size={16} /> Drawing</span>}
          </div>
          <div className="moment" ref={strip} role="slider" tabIndex={0} aria-label="Moment of the clip"
            aria-valuemin={0} aria-valuemax={opened.duration} aria-valuenow={spec.at} aria-valuetext={clock(spec.at)}
            onPointerDown={(event) => {
              pickMoment(event.clientX);
              const move = (e: PointerEvent) => pickMoment(e.clientX);
              const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
              window.addEventListener("pointermove", move);
              window.addEventListener("pointerup", up);
            }}
            onKeyDown={(event) => {
              const step = event.key === "ArrowLeft" ? -0.5 : event.key === "ArrowRight" ? 0.5 : 0;
              if (step) set({ at: Math.min(opened.duration - 0.05, Math.max(0, Math.round((spec.at + step) * 100) / 100)) });
            }}>
            <img src={mediaUrl(opened.strip)} alt="" draggable={false} />
            <i style={{ left: `${(spec.at / Math.max(0.1, opened.duration)) * 100}%` }} />
          </div>
          <p className="hint center">Drag along the clip to pick the moment: {clock(spec.at)}</p>
        </div>

        <div className="editor-tools">
          <div className="editor-tabs" role="tablist" aria-label="Cover tools">
            {TABS.map((item) => (
              <button key={item.id} role="tab" aria-selected={tab === item.id} className={tab === item.id ? "on" : ""}
                onClick={() => setTab(item.id)}>{item.label}</button>
            ))}
          </div>

          <div className="editor-panel" role="tabpanel">
            {tab === "text" && (
              <>
                <label>Headline
                  <input value={spec.text} maxLength={70} placeholder="A few big words"
                    onChange={(e) => set({ text: e.target.value, highlight: -1 })} />
                </label>
                <div className="chips" aria-label="Ideas">
                  {opened.suggestions.map((idea) => (
                    <button key={idea} className={spec.text === idea ? "on" : ""}
                      onClick={() => {
                        const count = idea.split(/\s+/).filter(Boolean).length;
                        set({ text: idea, highlight: count > 1 ? count - 1 : -1 });
                      }}>{idea}</button>
                  ))}
                </div>
                {words.length > 1 && (
                  <>
                    <p className="hint">Tap a word to give it the style's second colour.</p>
                    <div className="chips words" aria-label="Coloured word">
                      {words.map((word, i) => (
                        <button key={`${word}-${i}`} className={spec.highlight === i ? "on" : ""} aria-pressed={spec.highlight === i}
                          onClick={() => set({ highlight: spec.highlight === i ? -1 : i })}>{word}</button>
                      ))}
                    </div>
                  </>
                )}
                <div className="chips" aria-label="Where the headline goes">
                  {PLACES.map((item) => (
                    <button key={item.id} className={spec.place === item.id ? "on" : ""} aria-pressed={spec.place === item.id}
                      onClick={() => set({ place: item.id })}>{item.label}</button>
                  ))}
                </div>
                <label><span className="lbl">Size <span className="num">{Math.round(spec.size * 100)}%</span></span>
                  <input type="range" min={0.7} max={1.3} step={0.05} value={spec.size}
                    onChange={(e) => set({ size: Number(e.target.value) })} />
                </label>
              </>
            )}

            {tab === "style" && (
              <div className="cover-styles">
                {styleCards.map((item) => (
                  <button key={item.id} className={spec.style === item.id ? "on" : ""} aria-pressed={spec.style === item.id}
                    onClick={() => set({ style: item.id })}>
                    <img src={item.src} alt="" loading="lazy" />
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>
            )}

            {tab === "picture" && (
              <>
                {opened.has_source && (
                  <div className="chips" aria-label="Picture">
                    <button className={spec.picture === "clean" ? "on" : ""} onClick={() => set({ picture: "clean" })}>Clean picture</button>
                    <button className={spec.picture === "clip" ? "on" : ""} onClick={() => set({ picture: "clip" })}>With captions</button>
                  </div>
                )}
                <p className="hint">{opened.has_source
                  ? "Clean picture leaves out the clip's captions, so only your headline shows."
                  : "The original video is gone, so the picture comes from the finished clip."}</p>
                <label><span className="lbl">Zoom <span className="num">{Math.round(spec.zoom * 100)}%</span></span>
                  <input type="range" min={1} max={1.6} step={0.05} value={spec.zoom}
                    onChange={(e) => set({ zoom: Number(e.target.value) })} />
                </label>
                <label className="switch">
                  <input type="checkbox" checked={spec.pop} onChange={(e) => set({ pop: e.target.checked })} />
                  Brighter colours
                </label>
              </>
            )}

            {tab === "emoji" && (
              <>
                <p className="hint">One big emoji next to the headline.</p>
                <div className="sticker-grid">
                  <button className={`none ${spec.emoji === "" ? "on" : ""}`} onClick={() => set({ emoji: "" })}>None</button>
                  {opened.stickers.map((code) => (
                    <button key={code} className={spec.emoji === code ? "on" : ""} aria-pressed={spec.emoji === code}
                      onClick={() => set({ emoji: code })}>
                      <img src={mediaUrl(`/api/app/editor-sticker/${code}`)} alt={code} loading="lazy" />
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>

          <div className="cover-foot">
            <p className="hint">
              {uploaded
                ? "This clip is on YouTube. Save, then send the cover to show it there."
                : "Uploads use your saved cover. Without one, YouTube gets a frame from the middle of the clip."}
            </p>
            <div className="cover-actions">
              {uploaded && (
                <button className="app-btn" disabled={Boolean(busy)} onClick={() => void send()}>
                  {busy === "send" ? <><Loader2 className="spin" size={17} /> Sending</> : <><Send size={17} /> Send to YouTube</>}
                </button>
              )}
              {opened.saved && (
                <button className="reset" disabled={Boolean(busy)} onClick={() => void remove()}>
                  <RotateCcw size={15} /> Remove cover
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
