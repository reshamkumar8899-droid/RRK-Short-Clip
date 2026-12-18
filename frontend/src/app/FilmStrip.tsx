import { useEffect, useState } from "react";
import { call, mediaUrl, type AppClip } from "./api";

const FRAMES = 12;

/** The newest clips as frames on a slowly turning strip of film. Decoration only, so screen readers skip it. */
export default function FilmStrip({ count }: { count?: number }) {
  const [posters, setPosters] = useState<string[]>([]);

  useEffect(() => {
    call<AppClip[]>("GET", "/clips").then(
      (clips) => setPosters([...clips].sort((a, b) => b.modified - a.modified).slice(0, FRAMES).map((clip) => mediaUrl(clip.thumb))),
      () => setPosters([]),
    );
  }, [count]);

  // Enough frames to fill the strip; empty frames until there are clips.
  const half = Array.from({ length: FRAMES }, (_, i) => (posters.length ? posters[i % posters.length] : ""));

  return (
    <div className="reel" aria-hidden="true">
      <div className="reel-tilt">
        <div className="reel-run">
          {[...half, ...half].map((src, i) => (
            <span className="frame" key={i}>{src && <img src={src} alt="" loading="lazy" />}</span>
          ))}
        </div>
      </div>
    </div>
  );
}
