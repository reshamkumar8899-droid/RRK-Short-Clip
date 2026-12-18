import { useCallback, useEffect, useState, type FormEvent } from "react";
import toast from "react-hot-toast";
import { Film, House, Loader2, MonitorPlay, Radio, Settings2, type LucideIcon } from "lucide-react";
import { call, hasLogin, isNative, onThisPc, server, signIn, type Act, type Home } from "./api";
import HomeTab from "./HomeTab";
import ClipsTab from "./ClipsTab";
import AutoTab from "./AutoTab";
import SettingsTab from "./SettingsTab";
import MomentsView from "./MomentsView";
import { Footer, MadeBy, Intro } from "./Chrome";
import "./app.css";

type Tab = "home" | "clips" | "auto" | "settings";

const TABS: { id: Tab; label: string; icon: LucideIcon }[] = [
  { id: "home", label: "Create", icon: House },
  { id: "clips", label: "Clips", icon: Film },
  { id: "auto", label: "Autopilot", icon: Radio },
  { id: "settings", label: "Settings", icon: Settings2 },
];

/** A link shared from another app, by the phone's share sheet or the web app's share target. */
function takeSharedLink(): string {
  const query = new URLSearchParams(window.location.search);
  const text = [window.RrkShare?.take(), query.get("url"), query.get("text"), query.get("title")]
    .map((value) => value?.match(/https?:\/\/\S+/)?.[0])
    .find(Boolean);
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  return text || "";
}

function Logo() {
  return (
    <span className="app-logo">
      <img src="/icon.svg" alt="" width={30} height={30} />
      <span>Shorts<br />Studio</span>
    </span>
  );
}

function SignIn({ onDone }: { onDone: () => void }) {
  const [address, setAddress] = useState(server);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [trying, setTrying] = useState(onThisPc);

  useEffect(() => {
    // A server with its own password refuses this, and then the form is shown.
    if (onThisPc()) signIn("", "admin").then(onDone, () => setTrying(false));
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await signIn(address, password);
      onDone();
    } catch (reason) {
      setError(reason instanceof TypeError ? "That server address is not valid." : (reason as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (trying) return <main className="app-signin"><Loader2 className="spin" aria-label="Opening" /></main>;

  return (
    <main className="app-signin">
      <form onSubmit={submit}>
        <Logo />
        <h1>Paste it. Clip it.<br /><span className="glow">Post it.</span></h1>
        {isNative() && (
          <label>
            Server address
            <input value={address} onChange={(e) => setAddress(e.target.value)} required inputMode="url"
              autoCapitalize="none" autoCorrect="off" placeholder="clips.example.com" />
          </label>
        )}
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required
            autoComplete="current-password" />
        </label>
        {error && <p className="app-error" role="alert">{error}</p>}
        <button className="app-btn primary" disabled={busy}>
          {busy && <Loader2 className="spin" size={18} />} Sign in
        </button>
      </form>
      <MadeBy />
    </main>
  );
}

export default function AppShell() {
  const [signedIn, setSignedIn] = useState(hasLogin);
  const [tab, setTab] = useState<Tab>("home");
  // An open scan lives in the address (#moments/<id>), so a reload keeps it open.
  const [scan, setScan] = useState(() => decodeURIComponent(window.location.hash.match(/^#moments\/(.+)$/)?.[1] || ""));
  const [home, setHome] = useState<Home | null>(null);
  const [offline, setOffline] = useState("");
  const [shared, setShared] = useState(takeSharedLink);
  const clearShared = useCallback(() => setShared(""), []);

  const refresh = useCallback(async () => {
    try {
      setHome(await call<Home>("GET", "/home"));
      setOffline("");
    } catch (reason) {
      setOffline((reason as Error).message);
    }
  }, []);

  useEffect(() => {
    const out = () => setSignedIn(false);
    const link = () => {
      const found = takeSharedLink();
      if (!found) return;
      setShared(found);
      setTab("home");
    };
    // The Back button closes an open scan.
    const moved = () => setScan(decodeURIComponent(window.location.hash.match(/^#moments\/(.+)$/)?.[1] || ""));
    window.addEventListener("signed-out", out);
    window.addEventListener("shared-link", link);
    window.addEventListener("popstate", moved);
    return () => {
      window.removeEventListener("signed-out", out);
      window.removeEventListener("shared-link", link);
      window.removeEventListener("popstate", moved);
    };
  }, []);

  // The bar turns dark on light pages, and once the red hero has scrolled away.
  const [pastHero, setPastHero] = useState(false);
  const [focus, setFocus] = useState("");  // which Settings row to open, e.g. "storage"
  useEffect(() => {
    const check = () => {
      const hero = document.querySelector(".hero");
      setPastHero(!hero || hero.getBoundingClientRect().bottom < 70);
    };
    check();
    window.addEventListener("scroll", check, { passive: true });
    window.addEventListener("resize", check);
    return () => {
      window.removeEventListener("scroll", check);
      window.removeEventListener("resize", check);
    };
  }, [tab, scan, signedIn]);

  const busy = Boolean(home?.running);
  useEffect(() => {
    if (!signedIn) return;
    const tick = () => {
      if (!document.hidden) void refresh();
    };
    tick();
    const timer = setInterval(tick, busy ? 3000 : 12000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [signedIn, busy, refresh]);

  if (!signedIn) return <SignIn onDone={() => setSignedIn(true)} />;

  const act: Act = async (work, done) => {
    try {
      await work();
      if (done) toast.success(done);
      await refresh();
      return true;
    } catch (reason) {
      toast.error((reason as Error).message);
      return false;
    }
  };
  const openScan = (id: string) => {
    setScan(id);
    window.history.pushState(null, "", id ? `#moments/${encodeURIComponent(id)}` : window.location.pathname);
    window.scrollTo(0, 0);
  };
  const go = (id: Tab) => {
    if (scan) openScan("");
    setFocus("");
    setTab(id);
    window.scrollTo(0, 0);
  };
  const openStorage = () => {
    go("settings");
    setFocus("storage");
  };

  // The one button that matters most right now.
  const needsYouTube = Boolean(home && !home.youtube);
  const lead = () => {
    if (needsYouTube) return go("settings");
    go("home");
    setTimeout(() => document.getElementById("link")?.focus(), 50);
  };

  // Each page has its own colour, like a section of one long site.
  const page = scan ? "moments" : tab;
  const tone = scan ? "dark" : tab === "home" ? "hot" : "paper";

  return (
    <div className="app" data-page={page} data-tone={tone}>
      <Intro />
      <header className="app-top" data-tone={tone === "hot" && pastHero ? "paper" : tone}>
        <div className="app-bar">
          <Logo />
          <nav className="app-nav" aria-label="Main">
            {TABS.map(({ id, label, icon: Icon }) => (
              <button key={id} className={tab === id ? "on" : ""} aria-current={tab === id ? "page" : undefined}
                onClick={() => go(id)}>
                <span className="icon">
                  <Icon size={19} strokeWidth={tab === id ? 2.3 : 1.8} />
                  {id === "home" && busy && <i className="dot" />}
                </span>
                {label}
              </button>
            ))}
          </nav>
          <div className="app-pills">
            <button className={`pill ${home?.youtube ? "on" : ""}`} onClick={() => go("settings")}
              title={home?.youtube ? `YouTube: ${home.youtube.name}` : "YouTube is not connected"}>
              <MonitorPlay size={15} /> <span>{home?.youtube ? "On" : "Off"}</span>
            </button>
            <button className="pill" onClick={() => go("clips")} title="Clips saved">
              <Film size={15} /> <span className="num">{String(home?.counts.clips ?? 0).padStart(3, "0")}</span>
              {Boolean(home?.counts.waiting) && <i className="badge-dot" aria-label={`${home?.counts.waiting} waiting`} />}
            </button>
          </div>
          <button className="app-btn primary cta" onClick={lead}>
            {needsYouTube ? "Connect YouTube" : "Make clips"}
          </button>
        </div>
      </header>
      <main className="app-main">
        {offline && <p className="app-banner" role="status">{offline}</p>}
        {scan ? (
          <MomentsView key={scan} id={scan} close={() => openScan("")} youtube={home?.youtube?.name} />
        ) : (
          <>
            {tab === "home" && (
              <HomeTab home={home} act={act} shared={shared} clearShared={clearShared} openScan={openScan}
                openClips={() => go("clips")} openSettings={() => go("settings")} />
            )}
            {tab === "clips" && <ClipsTab home={home} openHome={() => go("home")} openStorage={openStorage} />}
            {tab === "auto" && <AutoTab home={home} act={act} />}
            {tab === "settings" && <SettingsTab key={focus} home={home} act={act} focus={focus} />}
          </>
        )}
      </main>
      <Footer go={go} />
      <MadeBy />
    </div>
  );
}
