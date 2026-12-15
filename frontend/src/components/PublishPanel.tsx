import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { request } from "../api/client";
import type { StudioClip } from "../types";

type Platform = "youtube" | "instagram";
type Account = { id: string; name: string };
type Accounts = Record<Platform, Account | null>;
type Receipt = { privacy: string; video_id: string; url: string; studio_url?: string; cover?: string };
type Metadata = { title: string; description: string; tags: string[] };
const names = { youtube: "YouTube Shorts", instagram: "Instagram Reels" };

export default function PublishPanel({ clip }: { clip: StudioClip | null }) {
  const [platform, select] = useState<Platform>("youtube");
  const [accounts, setAccounts] = useState<Accounts>({ youtube: null, instagram: null });
  const [token, setToken] = useState("");
  const [clientFile, setClientFile] = useState<File | null>(null);
  const [privacy, setPrivacy] = useState("private");
  const [title, setTitle] = useState(clip?.title || "");
  const [description, setDescription] = useState(clip?.description || "");
  const [tags, setTags] = useState(clip?.tags?.join(", ") || "");
  const [frame, setFrame] = useState(0.45);
  const [busy, setBusy] = useState("");
  const [awaitingVidIQ, setAwaitingVidIQ] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [pending, setPending] = useState(false);
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState("");
  const account = accounts[platform];
  const file = encodeURIComponent(clip?.filename || "");
  const base = "/api/studio";
  const seconds = (fraction: number) => Number(((clip?.duration || 1) * fraction).toFixed(2));
  const post = <T,>(path: string, data: unknown) => request<T>(base + path, {method: "POST", body: JSON.stringify(data)});

  useEffect(() => {
    let active = true;
    request<Accounts>(base + "/platforms").then(data => { if (active) setAccounts(data); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setReceipt(null); setPending(false); setChecked(false); setError("");
    if (account && file) {
      post<{receipt: Receipt | null; pending: boolean}>(`/clips/${file}/platforms/${platform}/status`, {account_id: account.id})
        .then(data => { if (active) { setReceipt(data.receipt); setPending(data.pending); if (data.receipt && platform === "youtube") setPrivacy(data.receipt.privacy); } })
        .catch(e => { if (active) setError(e.message); });
    }
    return () => { active = false; };
  }, [account?.id, platform, file]);

  useEffect(() => {
    if (!awaitingVidIQ || !accounts.youtube || !file) return;
    const accountId = accounts.youtube.id;
    let active = true;
    const refresh = () => {
      post<Metadata>(`/clips/${file}/platforms/youtube/metadata`, {account_id: accountId})
        .then(data => {
          if (!active) return;
          setTitle(data.title); setDescription(data.description); setTags(data.tags.join(", "));
          setAwaitingVidIQ(false);
          toast.success("Loaded the saved YouTube Studio metadata");
        }).catch(e => { if (active) setError(e.message); });
    };
    window.addEventListener("focus", refresh);
    return () => { active = false; window.removeEventListener("focus", refresh); };
  }, [awaitingVidIQ, accounts.youtube?.id, file]);

  async function prepareVidIQ() {
    if (!clip || !accounts.youtube) return;
    const tab = window.open("about:blank", "_blank");
    if (tab) {
      tab.opener = null;
      tab.document.title = "Preparing your Short";
      tab.document.body.textContent = "Preparing the selected clip for vidIQ. Its YouTube Studio edit page will open here.";
    }
    try {
      const result = await post<Receipt>(`/clips/${file}/publish/youtube`, {
        account_id: accounts.youtube.id, title: title.trim(), description,
        tags: tags.split(",").map(t => t.trim()).filter(Boolean), privacy: "private", cover_seconds: seconds(frame)
      });
      if (platform === "youtube") { setReceipt(result); setPrivacy(result.privacy); }
      if (!result.studio_url) throw Error("The YouTube Studio edit link is unavailable.");
      if (tab) {
        setAwaitingVidIQ(true);
        tab.location.replace(result.studio_url + "#shorts-studio-vidiq");
      } else {
        select("youtube"); setReceipt(result);
        toast("Open the vidIQ edit link below.");
      }
    } catch (err) { tab?.close(); throw err; }
  }

  async function act(label: string, fn: () => Promise<void>) {
    setBusy(label); setError("");
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(""); }
  }

  async function connect() {
    const client = clientFile && platform === "youtube" ? JSON.parse(await clientFile.text()) : null;
    const next = await post<Account>(`/platforms/${platform}/connect`, {client, token: platform === "instagram" ? token : null});
    setAccounts(prev => ({...prev, [platform]: next})); setToken(""); setClientFile(null);
  }

  async function publish() {
    if (!clip || !account) return;
    try {
      const result = await post<Receipt>(`/clips/${file}/publish/${platform}`, {
      account_id: account.id, title: title.trim(), description, tags: tags.split(",").map(t => t.trim()).filter(Boolean),
      privacy: platform === "instagram" ? "public" : privacy, cover_seconds: seconds(frame)
    });
      setReceipt(result); toast.success("Upload complete");
    } catch (err) {
      const status = await post<{pending:boolean; receipt:Receipt | null}>(`/clips/${file}/platforms/${platform}/status`, {account_id: account.id});
      setPending(status.pending); setReceipt(status.receipt);
      throw err;
    }
  }

  async function importMetadata() {
    if (!accounts.youtube) return;
    const data = await post<Metadata>(`/clips/${file}/platforms/youtube/metadata`, {account_id: accounts.youtube.id});
    setTitle(data.title); setDescription(data.description); setTags(data.tags.join(", "));
    toast.success("Loaded the saved YouTube Studio metadata");
  }

  return <section className="publish-fields">
    <h3>Publish a clip</h3>
    <fieldset disabled={Boolean(busy)} className="publish-fields">
      <label>Destination<select className="studio-select" value={platform} onChange={e => select(e.target.value as Platform)}>
        <option value="youtube">YouTube Shorts</option><option value="instagram">Instagram Reels</option>
      </select></label>
      {account ? <div className="publish-account"><strong>{account.name}</strong><button className="studio-btn ghost"
        onClick={() => void act("Disconnecting", async () => {
          await request(base + "/platforms/" + platform, {method:"DELETE"});
          setAccounts(prev => ({...prev, [platform]: null}));
        })}>Disconnect</button></div> : <>
        {platform === "youtube" ? <label>Google Desktop client JSON (if not already configured)
          <input type="file" accept=".json,application/json" onChange={e => setClientFile(e.target.files?.[0] || null)} /></label>
          : <label>Facebook Page access token for your linked professional account
            <input className="studio-input" type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} /></label>}
        <button className="studio-btn cyan" disabled={platform === "instagram" && !token.trim()}
          onClick={() => void act("Connecting", connect)}>Connect {names[platform]}</button>
      </>}
      {clip && <>
        <label>Title<input className="studio-input" maxLength={100} value={title} onChange={e => setTitle(e.target.value)} /></label>
        <label>Description<textarea className="studio-input" rows={4} maxLength={5000} value={description} onChange={e => setDescription(e.target.value)} /></label>
        <label>Tags, separated by commas<input className="studio-input" value={tags} onChange={e => setTags(e.target.value)} /></label>
        {accounts.youtube && !receipt && !pending && <button className="studio-btn cyan" disabled={!title.trim()}
          onClick={() => void act("Preparing YouTube draft", prepareVidIQ)}>Prepare private YouTube upload for vidIQ</button>}
        {accounts.youtube && <button className="studio-btn ghost" onClick={() => void act("Loading metadata", importMetadata)}>
          Import saved YouTube / vidIQ edits</button>}
        <span>Cover frame</span>
        <div className="publish-covers">{[0.15, 0.45, 0.75].map(f => <button key={f} type="button"
          aria-label={`Cover at ${seconds(f)} seconds`} aria-pressed={frame === f} onClick={() => setFrame(f)}>
          <img alt="" src={clip.thumb + "?at=" + seconds(f)} loading="lazy"/><small>{seconds(f)}s</small>
        </button>)}</div>
        {platform === "youtube" && <label>Visibility<select className="studio-select" value={privacy} onChange={e => setPrivacy(e.target.value)}>
          <option value="private">Private · review first</option><option value="unlisted">Unlisted</option><option value="public">Public</option>
        </select></label>}
        {pending ? <><p role="status">Publication is unconfirmed. Check the destination for this clip.</p>
          <label><span><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} /> I checked the account and the clip was never posted.</span></label>
          <button className="studio-btn" disabled={!checked} onClick={() => void act("Clearing attempt", async () => {
            await post(`/clips/${file}/platforms/${platform}/reset`, {account_id: account?.id});
            setPending(false); setChecked(false);
          })}>Allow a new upload attempt</button></>
        : receipt ? <>
          <p>{receipt.url ? <a href={receipt.url} target="_blank" rel="noreferrer">Open published clip</a> : `Published · ${receipt.video_id}`}</p>
          {receipt.studio_url && <><a className="studio-btn cyan" target="_blank" rel="noreferrer" onClick={() => setAwaitingVidIQ(true)} href={receipt.studio_url + "#shorts-studio-vidiq"}>Optimize in YouTube Studio with vidIQ</a>
            {receipt.privacy !== privacy && <button className="studio-btn pink" onClick={() => void act("Updating visibility", async () => {
              const updated = await post<Receipt>(`/clips/${file}/platforms/youtube/visibility`, {account_id: account?.id, privacy});
              setReceipt(updated); toast.success("YouTube visibility: " + updated.privacy);
            })}>Set existing Short to {privacy}</button>}
            <small>Use Magic Fill for the title, description and tags. Save your edits, then import them here for Reels.</small>
            <button className="studio-btn ghost" onClick={() => void act("Applying cover", async () => {
              const data = await post<{message: string}>(`/clips/${file}/platforms/youtube/cover`, {account_id: account?.id, cover_seconds:seconds(frame)});
              setReceipt({...receipt, cover:data.message});
            })}>Apply selected cover</button></>}
          {receipt.cover && <small>{receipt.cover}</small>}
        </> : <button className="studio-btn pink" disabled={!account || !title.trim()}
          onClick={() => void act("Uploading", publish)}>Upload {platform === "instagram" ? "public Reel" : privacy + " Short"}{account ? " to " + account.name : ""}</button>}
      </>}
    </fieldset>
    {busy && <p role="status">{busy === "Connecting" && platform === "youtube" ? "Finish Google sign-in in the browser window…" : busy + "…"}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
