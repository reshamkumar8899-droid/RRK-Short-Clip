import { useState, useEffect } from "react";
import { useStore } from "../store/useStore";
import AnimatedButton from "./AnimatedButton";
import type { TrainingConfig, Model } from "../types";

const METHODS = ["sft", "lora", "qlora", "dpo", "grpo"] as const;

interface Props {
  onStart: (config: TrainingConfig) => void;
  loading?: boolean;
  disabled?: boolean;
}

export default function TrainingConfigForm({ onStart, loading, disabled }: Props) {
  const models = useStore((s) => s.models);
  const datasets = useStore((s) => s.datasets);
  const loadModels = useStore((s) => s.loadModels);
  const loadDatasets = useStore((s) => s.loadDatasets);

  const [selectedModel, setSelectedModel] = useState<Model | null>(null);
  const [method, setMethod] = useState<(typeof METHODS)[number]>("qlora");
  const [datasetId, setDatasetId] = useState<number>(0);
  const [lr, setLr] = useState("2e-4");
  const [epochs, setEpochs] = useState("3");
  const [batch, setBatch] = useState("4");
  const [seqLen, setSeqLen] = useState("2048");
  const [loraRank, setLoraRank] = useState("16");
  const [loraAlpha, setLoraAlpha] = useState("16");

  useEffect(() => {
    loadModels();
    loadDatasets();
  }, [loadModels, loadDatasets]);

  useEffect(() => {
    if (models.length && !selectedModel) setSelectedModel(models[0]);
  }, [models, selectedModel]);

  useEffect(() => {
    if (datasets.length && !datasetId) setDatasetId(datasets[0].id);
  }, [datasets, datasetId]);

  const handleSubmit = () => {
    if (!selectedModel || !datasetId) return;
    onStart({
      base_model: selectedModel.id,
      method,
      dataset_id: datasetId,
      hyperparameters: {
        learning_rate: parseFloat(lr) || 2e-4,
        epochs: parseInt(epochs) || 3,
        batch_size: parseInt(batch) || 4,
        max_seq_length: parseInt(seqLen) || 2048,
        lora_rank: parseInt(loraRank) || 16,
        lora_alpha: parseInt(loraAlpha) || 16,
      },
    });
  };

  const showLora = method === "lora" || method === "qlora";

  return (
    <div className="space-y-6">
      <div>
        <label className="block text-xs font-medium text-muted mb-2 uppercase tracking-wider">
          Base Model
        </label>
        <select
          value={selectedModel?.id || ""}
          onChange={(e) => setSelectedModel(models.find((m) => m.id === e.target.value) || null)}
          disabled={disabled}
          className="input-field"
        >
          {models.map((m) => (
            <option key={m.id} value={m.id} className="bg-neutral-900">
              {m.name} ({m.parameters})
            </option>
          ))}
        </select>
        {selectedModel && (
          <p className="text-xs text-muted mt-1">
            Estimated VRAM: {selectedModel.vram_estimate}
          </p>
        )}
      </div>

      <div>
        <label className="block text-xs font-medium text-muted mb-2 uppercase tracking-wider">
          Training Method
        </label>
        <div className="flex flex-wrap gap-2">
          {METHODS.map((m) => (
            <button
              key={m}
              onClick={() => setMethod(m)}
              disabled={disabled}
              className={`px-4 py-2 rounded-full text-xs font-semibold lowercase tracking-wider transition-all cursor-pointer ${
                method === m
                  ? "bg-brass text-brassink"
                  : "bg-paper3 text-muted hover:text-ink border border-rule"
              }`}
            >
              {m}
            </button>
          ))}
        </div>
      </div>

      <div>
        <label className="block text-xs font-medium text-muted mb-2 uppercase tracking-wider">
          Dataset
        </label>
        <select
          value={datasetId}
          onChange={(e) => setDatasetId(Number(e.target.value))}
          disabled={disabled}
          className="input-field"
        >
          <option value={0} className="bg-neutral-900" disabled>
            Select a dataset
          </option>
          {datasets.map((d) => (
            <option key={d.id} value={d.id} className="bg-neutral-900">
              {d.name} ({d.row_count} rows)
            </option>
          ))}
        </select>
      </div>

      <div className="grid grid-cols-2 gap-4">
        {[
          { label: "Learning Rate", value: lr, set: setLr },
          { label: "Epochs", value: epochs, set: setEpochs },
          { label: "Batch Size", value: batch, set: setBatch },
          { label: "Max Seq Length", value: seqLen, set: setSeqLen },
        ].map(({ label, value, set }) => (
          <div key={label}>
            <label className="block text-xs text-muted mb-1">{label}</label>
            <input
              type="text"
              value={value}
              onChange={(e) => set(e.target.value)}
              disabled={disabled}
              className="input-field"
            />
          </div>
        ))}
        {showLora && (
          <>
            <div>
              <label className="block text-xs text-muted mb-1">LoRA Rank</label>
              <input
                type="text"
                value={loraRank}
                onChange={(e) => setLoraRank(e.target.value)}
                disabled={disabled}
                className="input-field"
              />
            </div>
            <div>
              <label className="block text-xs text-muted mb-1">LoRA Alpha</label>
              <input
                type="text"
                value={loraAlpha}
                onChange={(e) => setLoraAlpha(e.target.value)}
                disabled={disabled}
                className="input-field"
              />
            </div>
          </>
        )}
      </div>

      <AnimatedButton onClick={handleSubmit} loading={loading} disabled={disabled || !datasetId} className="w-full">
        Start Clipping
      </AnimatedButton>
    </div>
  );
}
