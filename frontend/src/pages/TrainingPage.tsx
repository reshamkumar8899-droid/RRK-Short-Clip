import { useState } from "react";
import toast from "react-hot-toast";
import GlassCard from "../components/GlassCard";
import TrainingConfigForm from "../components/TrainingConfigForm";
import TrainingMonitor from "../components/TrainingMonitor";
import * as api from "../api/client";
import { useStore } from "../store/useStore";
import type { TrainingConfig, TrainingJob } from "../types";

export default function TrainingPage() {
  const jobs = useStore((s) => s.jobs);
  const updateJob = useStore((s) => s.updateJob);
  const [activeJob, setActiveJob] = useState<TrainingJob | null>(null);
  const [starting, setStarting] = useState(false);

  const handleStart = async (config: TrainingConfig) => {
    setStarting(true);
    try {
      const job = await api.startTraining(config);
      updateJob(job);
      setActiveJob(job);
      toast.success("Training started!");
    } catch (err: any) {
      toast.error(err.message || "Failed to start training");
    } finally {
      setStarting(false);
    }
  };

  const monitorJob = activeJob
    ? jobs.find((j) => j.id === activeJob.id) || activeJob
    : null;

  const isRunning = monitorJob?.status === "running" || monitorJob?.status === "pending";

  return (
    <div className="space-y-6">
      <div>
        <p className="eyebrow mb-2">studio · clipper</p>
        <h1 className="font-display text-3xl lowercase text-ink">ai clipper</h1>
        <p className="text-sm text-muted mt-1 lowercase">
          configure and monitor your ai clipping jobs
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard>
          <h2 className="eyebrow mb-5">
            configuration
          </h2>
          <TrainingConfigForm
            onStart={handleStart}
            loading={starting}
            disabled={isRunning}
          />
        </GlassCard>

        <GlassCard>
          <h2 className="eyebrow mb-5">
            monitor
          </h2>
          {monitorJob ? (
            <TrainingMonitor job={monitorJob} />
          ) : (
            <div className="flex flex-col items-center justify-center h-64 text-muted text-sm lowercase">
              <p>no active clipping job</p>
              <p className="text-xs text-muted mt-1">
                configure your model and start clipping
              </p>
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}
