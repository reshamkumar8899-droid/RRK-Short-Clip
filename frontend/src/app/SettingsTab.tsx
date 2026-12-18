import { useState, type FormEvent, type ReactNode } from "react";
import { Check, KeyRound, Loader2, LogOut, MonitorPlay, Sparkles } from "lucide-react";
import { call, isNative, server, signOut, type Act, type Home } from "./api";

export default function SettingsTab({ home, act }: { home: Home | null; act: Act }) {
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
          <button className={home.youtube ? "link" : "app-btn primary"} disabled={signing} onClick={() => void connectYouTube()}>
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

      <KeyCard act={act} connected={home?.ai} icon={<Sparkles size={18} />} name="AI titles"
        about="Better titles, hooks and descriptions. Free." path="/ai" min={20}
        placeholder="Paste your Google AI key"
        hint={<>Get a free key at <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">aistudio.google.com/apikey</a>.</>} />

      <KeyCard act={act} connected={home?.vidiq} icon={<KeyRound size={18} />} name="vidIQ"
        about="Titles, hashtags and tags people search for. Optional." path="/vidiq" min={10}
        placeholder="Paste your vidIQ API key" hint={<>Find it at app.vidiq.com under Account Settings, MCP.</>} />

      {isNative() && <p className="hint">Connected to {server().replace(/^https?:\/\//, "")}</p>}
      {home?.schedule.managed && <button className="app-btn" onClick={signOut}><LogOut size={17} /> Sign out</button>}
    </>
  );
}

type KeyCardProps = {
  act: Act; connected?: boolean; icon: ReactNode; name: string; about: string;
  path: string; min: number; placeholder: string; hint: ReactNode;
};

function KeyCard({ act, connected, icon, name, about, path, min, placeholder, hint }: KeyCardProps) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    if (await act(() => call("POST", path, { key }), `${name} connected.`)) {
      setKey("");
      setEditing(false);
    }
    setBusy(false);
  }

  return (
    <section className="app-card account">
      <span className="mark">{icon}</span>
      <div>
        <b>{name}</b>
        <small>{connected ? "Connected" : about}</small>
      </div>
      {connected && !editing ? (
        <button className="link" onClick={() => setEditing(true)}>Change key</button>
      ) : (
        <form onSubmit={save}>
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off"
            placeholder={placeholder} aria-label={`${name} key`} />
          <button className="app-btn" disabled={busy || key.trim().length < min}>
            {busy ? <Loader2 className="spin" size={18} /> : "Connect"}
          </button>
          <p className="hint">{hint}</p>
        </form>
      )}
    </section>
  );
}
