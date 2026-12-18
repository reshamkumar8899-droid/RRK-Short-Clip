import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { ChevronDown, CircleCheck, Lightbulb, Loader2, OctagonX, TriangleAlert } from "lucide-react";
import { call, type CheckItem, type CheckResult } from "./api";

const ICON = {
  stop: <OctagonX size={18} />, warn: <TriangleAlert size={18} />, tip: <Lightbulb size={18} />, ok: <CircleCheck size={18} />,
};

interface Props {
  filename: string;
  title: string;
  description: string;
  canWrite: boolean;
  setDescription: (text: string) => void;
  openEdit: () => void;
  openCover: () => void;
  onResult: (result: CheckResult | null) => void;
}

/** Before you post: what to look at before this clip goes public. */
export default function PostCheck({ filename, title, description, canWrite, setDescription, openEdit, openCover, onResult }: Props) {
  const [result, setResult] = useState<CheckResult | null>(null);
  const [round, setRound] = useState(0);
  const [showGood, setShowGood] = useState(false);
  const [busy, setBusy] = useState("");
  const path = `/clips/${encodeURIComponent(filename)}/check`;

  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      call<CheckResult>("POST", path, { title, description })
        .then((next) => {
          if (!live) return;
          setResult(next);
          onResult(next);
        })
        .catch(() => live && onResult(null));
    }, 450);
    return () => {
      live = false;
      clearTimeout(timer);
    };
    // onResult is a setter from the parent; it never changes what is checked.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [path, title, description, round]);

  async function answer(value: "yes" | "own") {
    if (!result) return;
    setBusy(value);
    try {
      await call("POST", "/permissions", { channel: result.channel, clip: filename, answer: value });
      toast.success(result.channel
        ? `Saved for every clip from ${result.channel}.`
        : "Saved for this clip.");
      setRound((n) => n + 1);
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function addCredit() {
    setBusy("credit");
    try {
      const reply = await call<{ description: string }>("POST", `${path}/credit`, { title, description });
      setDescription(reply.description);
      toast.success("Credit line added. Save or Make public keeps it.");
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setBusy("");
    }
  }

  if (!result) {
    return (
      <section className="post-check" aria-busy="true">
        <header><Loader2 className="spin" size={18} /> <b>Checking before you post…</b></header>
      </section>
    );
  }

  const needs = result.items.filter((item) => item.level !== "ok");
  const good = result.items.filter((item) => item.level === "ok");
  const tone = result.summary.stops ? "stop" : result.summary.warns ? "warn" : "ok";

  const actions = (item: CheckItem) => {
    switch (item.action) {
      case "permission":
        return (
          <div className="pc-actions">
            <button className="app-btn" disabled={Boolean(busy)} onClick={() => void answer("yes")}>
              {busy === "yes" ? <Loader2 className="spin" size={15} /> : null} Yes, I may use it
            </button>
            <button className="app-btn ghost" disabled={Boolean(busy)} onClick={() => void answer("own")}>
              {busy === "own" ? <Loader2 className="spin" size={15} /> : null} It's my video
            </button>
          </div>
        );
      case "credit":
        return canWrite ? (
          <div className="pc-actions">
            <button className="app-btn" disabled={Boolean(busy)} onClick={() => void addCredit()}>
              {busy === "credit" ? <Loader2 className="spin" size={15} /> : null} Add a credit line
            </button>
          </div>
        ) : null;
      case "edit":
        return <div className="pc-actions"><button className="app-btn" onClick={openEdit}>Edit clip</button></div>;
      case "cover":
        return <div className="pc-actions"><button className="app-btn ghost" onClick={openCover}>Make cover</button></div>;
      default:
        return null;
    }
  };

  return (
    <section className={`post-check ${tone}`} aria-label="Before you post">
      <header>
        {ICON[tone]}
        <span><small>Before you post</small><b>{result.summary.text}</b></span>
      </header>
      <ul>
        {needs.map((item) => (
          <li key={item.id} className={item.level}>
            {ICON[item.level]}
            <div>
              <b>{item.title}</b>
              {item.detail && <p>{item.detail}</p>}
              {actions(item)}
            </div>
          </li>
        ))}
      </ul>
      {good.length > 0 && (
        <>
          <button className="pc-more" aria-expanded={showGood} onClick={() => setShowGood(!showGood)}>
            <ChevronDown size={16} className={showGood ? "up" : ""} /> {good.length} thing{good.length > 1 ? "s" : ""} look good
          </button>
          {showGood && (
            <ul className="pc-good">
              {good.map((item) => (
                <li key={item.id} className="ok">
                  {ICON.ok}
                  <div><b>{item.title}</b>{item.detail && <p>{item.detail}</p>}</div>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
