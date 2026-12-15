import { useState, type FormEvent } from "react";
import { Check, KeyRound, Loader2, LogOut, MonitorPlay } from "lucide-react";
import { call, isNative, server, signOut, type Act, type Home } from "./api";

export default function SettingsTab({ home, act }: { home: Home | null; act: Act }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    if (await act(() => call("POST", "/vidiq", { key }), "vidIQ is connected.")) {
      setKey("");
      setEditing(false);
    }
    setBusy(false);
  }

  return (
    <>
      <header className="app-head">
        <h1>Settings</h1>
        <p>Accounts and sign-in.</p>
      </header>

      <section className="app-card account">
        <span className="mark"><MonitorPlay size={18} /></span>
        <div>
          <b>YouTube</b>
          <small>
            {!home ? "Checking…" : home.youtube ? home.youtube.name
              : "To connect, open Web Studio on your PC and choose Publish a clip."}
          </small>
        </div>
        {home?.youtube && <i className="state public"><Check size={13} /> Connected</i>}
      </section>

      <section className="app-card account">
        <span className="mark"><KeyRound size={18} /></span>
        <div>
          <b>vidIQ</b>
          <small>{home?.vidiq ? "Connected" : "Titles, hashtags and tags people search for"}</small>
        </div>
        {home?.vidiq && !editing ? (
          <button className="link" onClick={() => setEditing(true)}>Change key</button>
        ) : (
          <form onSubmit={save}>
            <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off"
              placeholder="Paste your vidIQ API key" aria-label="vidIQ API key" />
            <button className="app-btn" disabled={busy || key.trim().length < 10}>
              {busy ? <Loader2 className="spin" size={18} /> : "Connect"}
            </button>
            <p className="hint">Find it at app.vidiq.com under Account Settings, MCP.</p>
          </form>
        )}
      </section>

      {isNative() && <p className="hint">Connected to {server().replace(/^https?:\/\//, "")}</p>}
      {home?.schedule.managed && <button className="app-btn" onClick={signOut}><LogOut size={17} /> Sign out</button>}
    </>
  );
}
