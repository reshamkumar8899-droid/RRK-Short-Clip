import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { clock, type Lane, type Scan } from "./api";

const LANES: { id: Lane; label: string }[] = [
  { id: "replays", label: "Replays" },
  { id: "chat", label: "Live chat" },
  { id: "comments", label: "Comments" },
  { id: "loudness", label: "Loudness" },
  { id: "reactions", label: "Reactions" },
];

const RIGHT = 14;
const TOP = 26;
const PLOT = 150;
const LANE = 22;
const AXIS = 26;

/** A nice tick step: about six labels across the whole video. */
function tickStep(duration: number): number {
  const steps = [10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];
  return steps.find((step) => duration / step <= 7) ?? 7200;
}

function path(values: number[], x: (i: number) => number, y: (v: number) => number): string {
  return values.map((value, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(value).toFixed(1)}`).join("");
}

interface Props {
  scan: Scan;
  picked: Set<number>;
  onPeak: (n: number) => void;
}

export default function HeatGraph({ scan, picked, onPeak }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const watch = new ResizeObserver(([entry]) => setWidth(Math.max(320, Math.round(entry.contentRect.width))));
    watch.observe(element);
    return () => watch.disconnect();
  }, []);

  const LEFT = width < 520 ? 64 : 76;
  const lanes = LANES.filter((lane) => scan.lanes[lane.id]?.length);
  const height = TOP + PLOT + 14 + lanes.length * LANE + AXIS;
  const count = scan.heat.length;
  const inner = width - LEFT - RIGHT;
  const x = (i: number) => LEFT + (count > 1 ? (i / (count - 1)) * inner : 0);
  const atTime = (seconds: number) => LEFT + Math.min(1, seconds / scan.duration) * inner;
  const y = (value: number) => TOP + PLOT - (value / 100) * PLOT;
  const line = useMemo(() => path(scan.heat, x, y), [scan.heat, width]); // eslint-disable-line react-hooks/exhaustive-deps
  const area = `${line}L${x(count - 1).toFixed(1)},${TOP + PLOT}L${LEFT},${TOP + PLOT}Z`;
  const step = tickStep(scan.duration);
  const ticks: number[] = [];
  for (let t = 0; t <= scan.duration; t += step) ticks.push(t);
  const laneTop = TOP + PLOT + 14;

  function move(event: PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const px = event.clientX - rect.left;
    if (px < LEFT || px > width - RIGHT) return setHover(null);
    setHover(Math.round(((px - LEFT) / inner) * (count - 1)));
  }

  const best = scan.moments[0];
  return (
    <div className="heat" ref={box}>
      <svg width={width} height={height} role="img" onPointerMove={move} onPointerLeave={() => setHover(null)}
        aria-label={`Heat across ${clock(scan.duration)} of video.${best ? ` The hottest moment is at ${clock(best.peak)}.` : ""}`}>
        <defs>
          <linearGradient id="heat-fill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#2f8bff" stopOpacity="0.45" />
            <stop offset="100%" stopColor="#2f8bff" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0, 50, 100].map((value) => (
          <g key={value}>
            <line x1={LEFT} x2={width - RIGHT} y1={y(value)} y2={y(value)} className="grid" />
            <text x={LEFT - 10} y={y(value) + 4} textAnchor="end" className="axis">{value}</text>
          </g>
        ))}
        <text x={0} y={TOP + 4} className="axis label">Heat</text>
        <path d={area} fill="url(#heat-fill)" />
        <path d={line} className="heat-line" />

        {lanes.map((lane, row) => {
          const values = scan.lanes[lane.id] ?? [];
          const top = laneTop + row * LANE;
          const ly = (value: number) => top + LANE - 4 - (value / 100) * (LANE - 7);
          return (
            <g key={lane.id}>
              <text x={0} y={top + LANE - 7} className="axis">{lane.label}</text>
              <path d={path(values, x, ly)} className="lane-line" />
            </g>
          );
        })}

        {ticks.map((t) => (
          <text key={t} x={atTime(t)} y={height - 6} textAnchor={t === 0 ? "start" : "middle"} className="axis">{clock(t)}</text>
        ))}

        {hover !== null && (
          <g className="cursor">
            <line x1={x(hover)} x2={x(hover)} y1={TOP} y2={laneTop + lanes.length * LANE} />
            <circle cx={x(hover)} cy={y(scan.heat[hover])} r={4} />
          </g>
        )}

        {scan.moments.map((moment) => {
          const cx = atTime(moment.peak);
          const cy = Math.max(TOP - 8, y(moment.heat) - 14);
          const on = picked.has(moment.n);
          return (
            <g key={moment.n} className={`peak${on ? " on" : ""}`} role="button" tabIndex={0}
              aria-label={`Moment ${moment.n} at ${clock(moment.peak)}`}
              onClick={() => onPeak(moment.n)}
              onKeyDown={(event) => (event.key === "Enter" || event.key === " ") && onPeak(moment.n)}>
              <line x1={cx} x2={cx} y1={cy + 9} y2={y(moment.heat)} />
              <circle cx={cx} cy={cy} r={10} />
              <text x={cx} y={cy + 4} textAnchor="middle">{moment.n}</text>
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <div className="heat-tip" style={{ left: Math.min(width - 130, Math.max(0, x(hover) - 60)) }}>
          <b>{clock(hover * scan.bucket)}</b> heat {scan.heat[hover]}
        </div>
      )}
    </div>
  );
}
