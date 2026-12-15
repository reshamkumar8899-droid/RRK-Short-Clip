import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from "recharts";

interface DataPoint {
  step: number;
  loss: number;
}

interface Props {
  data: DataPoint[];
}

const BRASS = "#e2a24a";

function CustomTooltip({ active, payload }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="card rounded-input px-3 py-2 text-xs">
      <p className="text-muted">Step {payload[0].payload.step}</p>
      <p className="text-ink font-semibold">Loss: {payload[0].value.toFixed(4)}</p>
    </div>
  );
}

export default function LossChart({ data }: Props) {
  if (!data.length) {
    return (
      <div className="flex items-center justify-center h-48 text-muted text-sm lowercase">
        waiting for clipping data…
      </div>
    );
  }
  return (
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={data} margin={{ top: 8, right: 8, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
        <XAxis
          dataKey="step"
          stroke="rgba(255,255,255,0.14)"
          tick={{ fill: "#8a8a90", fontSize: 11 }}
        />
        <YAxis
          stroke="rgba(255,255,255,0.14)"
          tick={{ fill: "#8a8a90", fontSize: 11 }}
          domain={["auto", "auto"]}
        />
        <Tooltip content={<CustomTooltip />} />
        <Line
          type="monotone"
          dataKey="loss"
          stroke={BRASS}
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 4, fill: BRASS }}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}
