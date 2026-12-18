import { useEffect, useState, type CSSProperties, type FormEvent } from "react";
import toast from "react-hot-toast";
import { AlertTriangle, Loader2, Play, Plus, X } from "lucide-react";
import { call, flavor, type Act, type Home } from "./api";

const shortName = (url: string) =>
  url.replace(/^https?:\/\/(www\.)?youtube\.com\//, "").replace(/^channel\//, "");

export default function AutoTab({ home, act }: { home: Home | null; act: Act }) {
  const [channels, setChannels] = useState<string[] | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    call<string[]>("GET", "/channels").then(setChannels, (reason: Error) => {
      toast.error(reason.message);
      setChannels([]);
    });
  }, []);

  async function change(path: string, channel: string, done: string) {
    setBusy(true);
    const worked = await act(async () => setChannels(await call<string[]>("POST", path, { channel })), done);
    setBusy(false);
    return worked;
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    if (await change("/channels", text, "Channel added.")) setText("");
  }

  const plan = home?.schedule;
  const last = home?.last_run;

  const slots = [6, 12, 24];

  return (
    <>
      <header className="app-head big">
        <h1>Auto<br />pilot</h1>
        <p className="micro">New videos from your channels are clipped for you and uploaded as private.</p>
      </header>

      <section className="pack">
        <div className="pack-left">
          <p className="micro">{plan?.on ? "Autopilot is on" : "Autopilot is paused"}</p>
          <h2 className="stack">
            Check<br />{plan?.hours === 24 ? "once" : "every"}<br />
            <span className="outline">{plan?.hours === 24 ? "a day" : `${plan?.hours ?? 12} hours`}</span>
          </h2>

          <p className="micro dim">Your channels</p>
          <ul className="tiles">
            {channels?.map((url) => {
              const name = shortName(url);
              return (
                <li key={url} style={{ "--flavor": flavor(url).bg, "--fink": flavor(url).ink } as CSSProperties}>
                  <span className="letter">{name.replace("@", "").charAt(0).toUpperCase()}</span>
                  <b>{name}</b>
                  <button disabled={busy} aria-label={`Remove ${name}`}
                    onClick={() => void change("/channels/remove", url, "Channel removed.")}><X size={15} /></button>
                </li>
              );
            })}
          </ul>
          {channels?.length === 0 && <p className="hint">No channels yet. Add one that you own or have permission to clip.</p>}
          <form className="app-add" onSubmit={add}>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder="@channelname or link"
              aria-label="Channel" autoCapitalize="none" autoCorrect="off" />
            <button className="app-btn primary" disabled={busy || text.trim().length < 2} aria-label="Add channel">
              {busy ? <Loader2 className="spin" size={18} /> : <Plus size={20} />}
            </button>
          </form>
        </div>

        <div className="pack-right">
          {plan && (
            <>
              <div className={`orb${plan.on ? " on" : ""}`}>
                {slots.map((hours, i) => (
                  <button key={hours} className={`slot${plan.hours === hours ? " on" : ""}`} aria-pressed={plan.hours === hours}
                    style={{ "--i": i - 1 } as CSSProperties}
                    onClick={() => void act(() => call("POST", "/schedule", { on: plan.on, hours }))}>
                    <b>{hours === 24 ? "1" : hours}</b>
                    <span>{hours === 24 ? "a day" : "hours"}</span>
                  </button>
                ))}
              </div>
              <div className="pack-actions">
                <button role="switch" aria-checked={plan.on} className="app-switch"
                  onClick={() => void act(() => call("POST", "/schedule", { on: !plan.on, hours: plan.hours }))}>
                  <i /><span>{plan.on ? "On" : "Off"}</span>
                </button>
                <button className="cream" disabled={home.running}
                  onClick={() => void act(() => call("POST", "/run"), "Checking your channels.")}>
                  {home.running ? <><Loader2 className="spin" size={18} /> Working now</> : <><Play size={17} /> Check now</>}
                </button>
              </div>
              <p className="micro dim center">Pick how often · switch it on · or check right now</p>
            </>
          )}
        </div>
      </section>

      {last && (
        <>
          <div className="app-sub"><h2>Last run</h2></div>
          <section className="app-card">
            <div className="row">
              <b>{last.made} made, {last.uploaded} uploaded</b>
              <small>
                {new Date(last.at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
              </small>
            </div>
            {last.problems.map((line) => <p className="problem" key={line}><AlertTriangle size={15} /> {line}</p>)}
          </section>
        </>
      )}
    </>
  );
}
