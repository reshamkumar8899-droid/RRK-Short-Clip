import { motion } from "framer-motion";
import { Cpu } from "lucide-react";
import type { Model } from "../types";

interface Props {
  model: Model;
  selected?: boolean;
  onSelect?: (model: Model) => void;
}

export default function ModelCard({ model, selected, onSelect }: Props) {
  return (
    <motion.div
      whileHover={{ y: -4 }}
      transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
      onClick={() => onSelect?.(model)}
      className={`cursor-pointer rounded-card border p-5 transition-colors ${
        selected
          ? "border-brass bg-paper3"
          : "border-rule bg-paper2 hover:border-rule2"
      }`}
    >
      <div className="flex items-start justify-between mb-3">
        <Cpu size={18} className={selected ? "text-brass" : "text-muted"} />
        <span className="badge-brass">{model.family}</span>
      </div>
      <h4 className="text-sm font-medium text-ink mb-1 truncate">{model.name}</h4>
      <p className="text-xs text-muted mb-3">{model.description}</p>
      <div className="flex items-center justify-between text-xs text-muted">
        <span>{model.parameters}</span>
        <span>{model.vram_estimate} VRAM</span>
      </div>
    </motion.div>
  );
}
