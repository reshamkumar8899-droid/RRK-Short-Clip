import { useEffect, useRef } from "react";

interface Props {
  logs: string[];
}

export default function TrainingConsole({ logs }: Props) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (ref.current) {
      ref.current.scrollTop = ref.current.scrollHeight;
    }
  }, [logs]);

  return (
    <div
      ref={ref}
      className="h-48 overflow-y-auto rounded-input bg-paper border border-rule p-4 font-mono text-xs leading-relaxed"
    >
      {logs.length === 0 && (
        <span className="text-muted">waiting for logs…</span>
      )}
      {logs.map((line, i) => (
        <div key={i} className="text-ok/80">
          <span className="text-muted mr-2 select-none">{String(i + 1).padStart(3, " ")}</span>
          {line}
        </div>
      ))}
    </div>
  );
}
