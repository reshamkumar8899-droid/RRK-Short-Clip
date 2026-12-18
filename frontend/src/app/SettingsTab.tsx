import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, Loader2, LogOut, Plus } from "lucide-react";
import { call, isNative, server, signOut, type Act, type Home } from "./api";
import StoragePanel from "./StoragePanel";

export default function SettingsTab({ home, act, focus = "" }: { home: Home | null; act: Act; focus?: string }) {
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
    <section className="qa">
      <div className="qa-head">
        <h1 className="giant-word">Set<br />up</h1>
        <p>Everything to connect before your first upload. Each one takes a minute.</p>
      </div>
      <ol className="qa-list">
        <Row n={1} title="Connect YouTube" status={home?.youtube ? home.youtube.name : "Not connected"} done={Boolean(home?.youtube)}
          start={Boolean(home && !home.youtube)}>
          <p>
            {!home ? "Checking…" : signing ? "Finish the sign-in in your browser…" : home.youtube
              ? `Clips upload to ${home.youtube.name}, always as private first.`
              : home.pc ? "Connect the channel your clips go to. They are always uploaded as private."
              : "Connect YouTube on the PC that runs Shorts Studio."}
          </p>
          {home?.pc && !needsFile && (
            <button className={home.youtube ? "app-btn ghost" : "app-btn primary"} disabled={signing} onClick={() => void connectYouTube()}>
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
              <label className="app-btn primary file">
                {signing ? <Loader2 className="spin" size={18} /> : "Choose the Google file"}
                <input type="file" accept=".json,application/json" hidden disabled={signing}
                  onChange={(e) => { void chooseGoogleFile(e.target.files?.[0]); e.target.value = ""; }} />
              </label>
            </div>
          )}
        </Row>

        <Row n={2} title="Better titles with AI" status={home?.ai ? "Connected" : "Optional, free"} done={Boolean(home?.ai)}>
          <KeyForm act={act} connected={home?.ai} name="AI titles" path="/ai" min={20}
            about="Better titles, hooks and descriptions." placeholder="Paste your Google AI key"
            hint={<>Get a free key at <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">aistudio.google.com/apikey</a>.</>} />
        </Row>

        <Row n={3} title="Tags people search for" status={home?.vidiq ? "vidIQ connected" : "Optional"} done={Boolean(home?.vidiq)}>
          <KeyForm act={act} connected={home?.vidiq} name="vidIQ" path="/vidiq" min={10}
            about="Titles, hashtags and tags people search for, from vidIQ." placeholder="Paste your vidIQ API key"
            hint={<>Find it at app.vidiq.com under Account Settings, MCP.</>} />
        </Row>

        <Row n={4} title="Where do my clips go?">
          <p>Every clip is saved on the PC that runs Shorts Studio. When YouTube is connected, clips upload as
            private Shorts. Nothing goes public until you press Make public on a clip.</p>
        </Row>

        <Row n={5} title="Can I clip any video?">
          <p>Only videos you own or have permission to use. Each clip credits the channel it came from, but credit alone
            is not permission.</p>
        </Row>

        <Row n={6} title="Free up space" status="Delete old videos, clips and temporary files" start={focus === "storage"} jump={focus === "storage"}>
          <StoragePanel />
        </Row>

        {(isNative() || home?.schedule.managed) && (
          <Row n={7} title="This device" status={isNative() ? server().replace(/^https?:\/\//, "") : "Signed in"}>
            {isNative() && <p>This phone is connected to {server().replace(/^https?:\/\//, "")}.</p>}
            <button className="app-btn ghost" onClick={signOut}><LogOut size={17} /> Sign out</button>
          </Row>
        )}
      </ol>
    </section>
  );
}

function Row({ n, title, status, done, start = false, jump = false, children }: {
  n: number; title: string; status?: string; done?: boolean; start?: boolean; jump?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(start);
  const here = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (!jump || !here.current) return;
    const top = here.current.getBoundingClientRect().top + window.scrollY - 100;
    window.scrollTo({ top, behavior: "smooth" });
  }, [jump]);
  const id = `qa-${n}`;
  return (
    <li ref={here} className={open ? "open" : ""}>
      <button className="qa-q" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <span className="n">{String(n).padStart(2, "0")}</span>
        <span className="t">{title}{status && <small className={done ? "ok" : ""}>{done && <Check size={13} />} {status}</small>}</span>
        <span className="plus"><Plus size={18} /></span>
      </button>
      {open && <div className="qa-a" id={id}>{children}</div>}
    </li>
  );
}

type KeyFormProps = {
  act: Act; connected?: boolean; name: string; about: string;
  path: string; min: number; placeholder: string; hint: ReactNode;
};

function KeyForm({ act, connected, name, about, path, min, placeholder, hint }: KeyFormProps) {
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

  if (connected && !editing) {
    return (
      <>
        <p>{name} is connected. {about}</p>
        <button className="app-btn ghost" onClick={() => setEditing(true)}>Change key</button>
      </>
    );
  }
  return (
    <form className="key-form" onSubmit={save}>
      <p>{about}</p>
      <div className="app-add">
        <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off"
          placeholder={placeholder} aria-label={`${name} key`} />
        <button className="app-btn primary" disabled={busy || key.trim().length < min}>
          {busy ? <Loader2 className="spin" size={18} /> : "Connect"}
        </button>
      </div>
      <p className="hint">{hint}</p>
    </form>
  );
}
