import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Download, Play, Plus } from "lucide-react";
import * as api from "../api/client";
import type { Clip } from "../types";

export default function DashboardPage() {
  const [clips, setClips] = useState<Clip[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api
      .listClips()
      .then(setClips)
      .catch(() => setClips([]))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div>
      <div className="flex items-end justify-between mb-8 gap-4">
        <div>
          <p className="eyebrow mb-1.5">library</p>
          <h1 className="font-display lowercase text-2xl text-ink">clip gallery</h1>
        </div>
        <span className="readout">
          {clips.length} {clips.length === 1 ? "clip" : "clips"}
        </span>
      </div>

      {loading ? (
        <div className="card p-10 text-center text-muted lowercase">loading clips…</div>
      ) : clips.length === 0 ? (
        <div className="card p-10 text-center text-muted">
          <div className="mx-auto mb-4 grid h-12 w-12 place-items-center rounded-full bg-paper3 border border-rule">
            <Play size={22} className="text-muted ml-0.5" />
          </div>
          <p className="text-lg mb-2 lowercase">no clips found yet.</p>
          <p className="text-sm lowercase mb-6">
            clips you render with the studio land in <span className="readout">out/</span> and show up here.
          </p>
          <Link to="/studio" className="btn-primary">
            <Plus size={16} /> new clip job
          </Link>
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
          {clips.map((clip) => (
            <div key={clip.filename} className="card card-hover overflow-hidden flex flex-col">
              <div className="relative aspect-[9/16] bg-black">
                <video
                  src={clip.url}
                  controls
                  playsInline
                  preload="metadata"
                  className="w-full h-full object-cover"
                />
                <span className="absolute top-2 left-2 readout bg-black/70 px-2 py-1 rounded-full pointer-events-none">
                  {new Date(clip.modified * 1000).toLocaleDateString()}
                </span>
              </div>
              <div className="flex-1 p-4 min-w-0">
                <h3 className="text-sm font-medium text-ink leading-tight line-clamp-2 mb-2 break-words" title={clip.title}>
                  {clip.title}
                </h3>
                <div className="flex flex-wrap gap-2">
                  {clip.duration != null && (
                    <span className="readout bg-paper3 px-1.5 py-0.5 rounded-full">
                      {clip.duration.toFixed(1)}s
                    </span>
                  )}
                  <span className="readout bg-paper3 px-1.5 py-0.5 rounded-full">
                    {(clip.size / (1024 * 1024)).toFixed(1)} mb
                  </span>
                  {clip.style && (
                    <span className="readout bg-paper3 px-1.5 py-0.5 rounded-full">{clip.style}</span>
                  )}
                </div>
              </div>
              <div className="px-4 pb-4">
                <a
                  href={clip.url}
                  download={clip.filename}
                  className="btn-quiet w-full px-3 py-2 text-xs"
                >
                  <Download size={14} /> download
                </a>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
