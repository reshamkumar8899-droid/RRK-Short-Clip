import { useEffect } from "react";
import { motion } from "framer-motion";
import { Download, Package } from "lucide-react";
import GlassCard from "../components/GlassCard";
import { useStore } from "../store/useStore";

export default function ModelsPage() {
  const exports = useStore((s) => s.exports);
  const loadExports = useStore((s) => s.loadExports);

  useEffect(() => {
    loadExports();
  }, [loadExports]);

  return (
    <div className="space-y-6">
      <div>
        <p className="eyebrow mb-2">library · exports</p>
        <h1 className="font-display text-3xl lowercase text-ink">model exports</h1>
        <p className="text-sm text-muted mt-1 lowercase">
          browse and download your ai clipper model exports
        </p>
      </div>

      {exports.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-24 text-center">
          <div className="rounded-input bg-paper3 border border-rule p-6 mb-4">
            <Package className="h-10 w-10 text-muted" />
          </div>
          <p className="text-muted text-sm lowercase">no model exports yet</p>
          <p className="text-muted text-xs mt-1 lowercase">
            complete a clip job, then export it from the ai clipper page
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {exports.map((exp, i) => (
            <motion.div
              key={exp.id}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.05 }}
            >
              <GlassCard className="h-full">
                <div className="flex items-start justify-between mb-3">
                  <Download className="h-5 w-5 text-brass" />
                  <span
                    className={`text-xs px-2.5 py-1 rounded-full font-medium badge-brass`}
                  >
                    {exp.format}
                  </span>
                </div>
                <p className="text-sm font-medium text-ink truncate">
                  {exp.name || `export-${exp.id}`}
                </p>
                <p className="text-xs text-muted mt-1">
                  Job #{exp.training_job_id}
                </p>
                <p className="text-xs text-muted mt-2 truncate">
                  {exp.file_path || "Pending"}
                </p>
              </GlassCard>
            </motion.div>
          ))}
        </div>
      )}
    </div>
  );
}
