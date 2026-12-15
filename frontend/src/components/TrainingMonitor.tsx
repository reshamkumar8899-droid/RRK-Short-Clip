import { useEffect, useRef, useCallback } from "react";
import { motion } from "framer-motion";
import { Square } from "lucide-react";
import LossChart from "./LossChart";
import TrainingConsole from "./TrainingConsole";
import AnimatedButton from "./AnimatedButton";
import * as api from "../api/client";
import { useStore } from "../store/useStore";
import type { TrainingJob } from "../types";

interface Props {
  job: TrainingJob;
}

const STATUS_COLORS: Record<string, string> = {
  pending: "bg-warn",
  running: "bg-ok",
  completed: "bg-brass",
  failed: "bg-danger",
  stopped: "bg-muted",
};

export default function TrainingMonitor({ job }: Props) {
  const updateJob = useStore((s) => s.updateJob);
  const timer = useRef<ReturnType<typeof setInterval>>(undefined);

  const poll = useCallback(async () => {
    try {
      const fresh = await api.getTrainingStatus(job.id);
      updateJob(fresh);
    } catch {
      /* ignore polling errors */
    }
  }, [job.id, updateJob]);

  useEffect(() => {
    if (job.status === "running" || job.status === "pending") {
      timer.current = setInterval(poll, 2000);
      return () => clearInterval(timer.current);
    }
  }, [job.status, poll]);

  const handleStop = async () => {
    try {
      const stopped = await api.stopTraining(job.id);
      updateJob(stopped);
    } catch {
      /* ignore */
    }
  };

  const progress = job.progress ?? 0;
  const isActive = job.status === "running" || job.status === "pending";

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="relative">
            <div className={`h-3 w-3 rounded-full ${STATUS_COLORS[job.status] || "bg-muted"}`} />
            {isActive && (
              <motion.div
                className={`absolute inset-0 h-3 w-3 rounded-full ${STATUS_COLORS[job.status]}`}
                animate={{ scale: [1, 1.8], opacity: [0.6, 0] }}
                transition={{ duration: 1.2, repeat: Infinity }}
              />
            )}
          </div>
          <span className="text-sm font-medium text-ink capitalize">{job.status}</span>
        </div>
        <span className="readout">
          epoch {job.current_epoch || 0}/{job.total_epochs || 0}
        </span>
      </div>

      <div>
        <div className="flex items-center justify-between text-xs text-muted mb-1.5 lowercase">
          <span>progress</span>
          <span>{Math.round(progress)}%</span>
        </div>
        <div className="h-2 rounded-full bg-paper3 overflow-hidden">
          <motion.div
            className="h-full rounded-full bg-brass"
            initial={{ width: 0 }}
            animate={{ width: `${progress}%` }}
            transition={{ duration: 0.4 }}
          />
        </div>
      </div>

      <div>
        <h4 className="eyebrow mb-2">clipping loss</h4>
        <LossChart data={job.loss_history || []} />
      </div>

      <div>
        <h4 className="eyebrow mb-2">logs</h4>
        <TrainingConsole logs={job.logs || []} />
      </div>

      {isActive && (
        <AnimatedButton variant="danger" onClick={handleStop} className="w-full">
          <Square className="h-4 w-4" />
          stop clipping
        </AnimatedButton>
      )}

      {job.status === "completed" && job.metrics && (
        <div className="grid grid-cols-2 gap-3">
          {Object.entries(job.metrics).map(([k, v]) => (
            <div key={k} className="rounded-input bg-paper3 border border-rule p-3 text-center">
              <p className="eyebrow capitalize">{k.replace("_", " ")}</p>
              <p className="font-display text-xl text-ink tabular-nums">
                {typeof v === "number" ? v.toFixed(4) : v}
              </p>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
