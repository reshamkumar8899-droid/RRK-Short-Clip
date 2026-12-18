import { useState, type FormEvent } from "react";
import { Check, KeyRound, Loader2, LogOut, MonitorPlay } from "lucide-react";
import { call, isNative, server, signOut, type Act, type Home } from "./api";

export default function SettingsTab({ home, act }: { home: Home | null; act: Act }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [signing, setSigning] = useState(false);

  async function connectYouTube(client?: unknown) {
    setSigning(true);
    await act(() => call("POST", "/youtube", client ? { client } : undefined), "YouTube is connected.");
    setSigning(false);
  }

  async function chooseGoogleFile(file: File | undefined) {
    if (!file) return;
    let client: unknown;
    try {
      client = JSON.parse(await file.text());
    } catch {
      await act(() => Promise.reject(new Error("That is not the right file. Choose the .json file from Google.")));
      return;
    }
    await connectYouTube(client);
  }

  const needsFile = Boolean(home?.pc && !home.youtube && !home.google_file);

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
            {!home ? "Checking…" : signing ? "Finish the sign-in in your browser…" : home.youtube ? home.youtube.name
              : home.pc ? "Connect the channel your clips go to. They are always uploaded as private."
              : "Connect YouTube on the PC that runs Shorts Studio."}
          </small>
        </div>
        {home?.youtube && !signing && <i className="state public"><Check size={13} /> Connected</i>}
        {home?.pc && !needsFile && (
          <button className={home.youtube ? "link" : "app-btn"} disabled={signing} onClick={() => void connectYouTube()}>
            {signing ? <Loader2 className="spin" size={18} /> : home.youtube ? "Connect again" : "Connect YouTube"}
          </button>
        )}
        {needsFile && (
          <div className="steps">
            <p className="hint">First time only: YouTube needs a free Google file that lets Shorts Studio upload for you.</p>
            <ol>
              <li>Open <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noreferrer">Google Cloud</a> and
                make a project with any name.</li>
              <li>Turn on <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank"
                rel="noreferrer">YouTube Data API v3</a>.</li>
              <li>In <a href="https://console.cloud.google.com/auth/overview" target="_blank" rel="noreferrer">Google Auth
                Platform</a>, fill in the app name and your email, choose External, then on Audience click Publish app.</li>
              <li>Under Clients, create a client of type Desktop app and download its file.</li>
            </ol>
            <label className="app-btn file">
              {signing ? <Loader2 className="spin" size={18} /> : "Choose the Google file"}
              <input type="file" accept=".json,application/json" hidden disabled={signing}
                onChange={(e) => { void chooseGoogleFile(e.target.files?.[0]); e.target.value = ""; }} />
            </label>
          </div>
        )}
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
