import { useEffect, useState, type FormEvent } from "react";
import toast from "react-hot-toast";
import { AlertTriangle, Loader2, Play, Plus, X } from "lucide-react";
import { call, type Act, type Home } from "./api";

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

  return (
    <>
      <header className="app-head">
        <h1>Autopilot</h1>
        <p>New videos from these channels are clipped for you and uploaded as private.</p>
      </header>

      {plan && (
        <section className="app-card">
          <div className="row">
            <div>
              <b>{plan.managed ? `Check every ${plan.hours} hours` : "Runs on this PC"}</b>
              <small>
                {!plan.managed ? "Set the times in Auto Clips on the PC." : plan.on ? "Autopilot is on." : "Autopilot is paused."}
              </small>
            </div>
            {plan.managed && (
              <button role="switch" aria-checked={plan.on} aria-label="Autopilot" className="app-switch"
                onClick={() => void act(() => call("POST", "/schedule", { on: !plan.on, hours: plan.hours }))}>
                <i />
              </button>
            )}
          </div>
          {plan.managed && (
            <div className="app-filter" role="group" aria-label="How often">
              {[6, 12, 24].map((hours) => (
                <button key={hours} className={plan.hours === hours ? "on" : ""} aria-pressed={plan.hours === hours}
                  onClick={() => void act(() => call("POST", "/schedule", { on: plan.on, hours }))}>
                  {hours === 24 ? "Once a day" : `${hours} hours`}
                </button>
              ))}
            </div>
          )}
          <button className="app-btn" disabled={home.running}
            onClick={() => void act(() => call("POST", "/run"), "Checking your channels.")}>
            {home.running ? <><Loader2 className="spin" size={18} /> Working now</> : <><Play size={17} /> Check now</>}
          </button>
        </section>
      )}

      <div className="app-sub"><h2>Channels</h2></div>
      <form className="app-add" onSubmit={add}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="@channelname or link"
          aria-label="Channel" autoCapitalize="none" autoCorrect="off" />
        <button className="app-btn primary" disabled={busy || text.trim().length < 2} aria-label="Add channel">
          {busy ? <Loader2 className="spin" size={18} /> : <Plus size={20} />}
        </button>
      </form>
      {channels?.length === 0 && <p className="hint">No channels yet. Add one that you own or have permission to clip.</p>}
      <ul className="app-list">
        {channels?.map((url) => (
          <li key={url}>
            <span className="mark">{shortName(url).replace("@", "").charAt(0).toUpperCase()}</span>
            <div><b>{shortName(url)}</b></div>
            <button className="link" disabled={busy} aria-label={`Remove ${shortName(url)}`}
              onClick={() => void change("/channels/remove", url, "Channel removed.")}>
              <X size={18} />
            </button>
          </li>
        ))}
      </ul>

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
