import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { FLAVORS } from "./api";

const SEEN = "intro-seen";

/** The opening: clip cards burst out of the middle while a counter runs to 100. Once per visit. */
export function Intro() {
  const [show, setShow] = useState(() => {
    if (sessionStorage.getItem(SEEN)) return false;
    return !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });
  const [count, setCount] = useState(0);
  const bits = useMemo(
    () => Array.from({ length: 46 }, (_, i) => {
      const angle = (i / 46) * Math.PI * 2 + Math.random() * 0.4;
      const reach = 38 + Math.random() * 46;
      return {
        x: Math.cos(angle) * reach, y: Math.sin(angle) * reach * 0.8, z: Math.random() * 600 - 200,
        turn: Math.random() * 540 - 270, delay: Math.random() * 0.5, size: 0.55 + Math.random() * 1.1,
        colour: FLAVORS[i % FLAVORS.length].bg,
      };
    }),
    [],
  );

  useEffect(() => {
    if (!show) return;
    const started = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const done = Math.min(1, (now - started) / 2100);
      setCount(Math.round(100 * (1 - (1 - done) ** 2)));
      if (done < 1) frame = requestAnimationFrame(tick);
      else setTimeout(close, 250);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [show]);

  function close() {
    sessionStorage.setItem(SEEN, "1");
    setShow(false);
  }

  if (!show) return null;
  return (
    <div className="intro" role="presentation">
      <button className="skip" onClick={close}>Skip intro ▸</button>
      <div className="burst" aria-hidden="true">
        {bits.map((bit, i) => (
          <i key={i} style={{
            "--x": `${bit.x}vw`, "--y": `${bit.y}vh`, "--z": `${bit.z}px`, "--r": `${bit.turn}deg`,
            "--s": bit.size, "--d": `${bit.delay}s`, background: bit.colour,
          } as CSSProperties} />
        ))}
      </div>
      <span className="core" aria-hidden="true" />
      <p className="intro-name">Shorts Studio</p>
      <span className="count" aria-label={`Loading ${count}%`}>{String(count).padStart(3, "0")}<small>%</small></span>
    </div>
  );
}

/** The red band at the bottom of every page, with giant outlined words. */
/** The maker's name, in the bottom right corner of every page. */
export function MadeBy() {
  return <p className="corner-credit" aria-hidden="true">Made by <b>Resham_RRK</b></p>;
}

export function Footer({ go }: { go: (page: "home" | "clips" | "auto" | "settings") => void }) {
  return (
    <footer className="app-foot">
      <p className="giant" aria-hidden="true">Keep clipping</p>
      <div className="cols">
        <div>
          <b>Shorts Studio</b>
          <p>Long videos in, Shorts out. Runs on your own PC. Uploads stay private until you choose.</p>
        </div>
        <nav aria-label="Pages">
          <b>Pages</b>
          <button onClick={() => go("home")}>Create</button>
          <button onClick={() => go("clips")}>Clips</button>
          <button onClick={() => go("auto")}>Autopilot</button>
          <button onClick={() => go("settings")}>Settings</button>
        </nav>
        <div>
          <b>Fair use</b>
          <p>Only clip videos you own or have permission to use.</p>
        </div>
      </div>
    </footer>
  );
}
