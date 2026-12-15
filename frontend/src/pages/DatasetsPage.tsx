import { useEffect } from "react";
import { motion } from "framer-motion";
import { Database, FileText, Trash2 } from "lucide-react";
import toast from "react-hot-toast";
import GlassCard from "../components/GlassCard";
import FileUpload from "../components/FileUpload";
import AnimatedButton from "../components/AnimatedButton";
import * as api from "../api/client";
import { useStore } from "../store/useStore";

export default function DatasetsPage() {
  const datasets = useStore((s) => s.datasets);
  const loadDatasets = useStore((s) => s.loadDatasets);
  const removeDataset = useStore((s) => s.removeDataset);

  useEffect(() => {
    loadDatasets();
  }, [loadDatasets]);

  const handleUpload = async (file: File) => {
    try {
      await api.uploadDataset(file);
      toast.success(`Uploaded ${file.name}`);
      loadDatasets();
    } catch (err: any) {
      toast.error(err.message || `Failed to upload ${file.name}`);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await api.deleteDataset(id);
      removeDataset(id);
      toast.success("Dataset deleted");
    } catch (err: any) {
      toast.error(err.message || "Failed to delete");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <p className="eyebrow mb-2">library · datasets</p>
        <h1 className="font-display text-3xl lowercase text-ink">clip datasets</h1>
        <p className="text-sm text-muted mt-1 lowercase">
          upload jsonl or csv transcripts and clip instructions for your ai clipper
        </p>
      </div>

      <GlassCard>
        <FileUpload onUpload={handleUpload} />
      </GlassCard>

      {datasets.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <div className="rounded-input bg-paper3 border border-rule p-6 mb-4">
            <Database className="h-10 w-10 text-muted" />
          </div>
          <p className="text-muted text-sm lowercase">no clip datasets yet</p>
          <p className="text-muted text-xs mt-1 lowercase">
            drag and drop jsonl or csv files above
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {datasets.map((ds, i) => (
            <motion.div
              key={ds.id}
              initial={{ opacity: 0, x: -10 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: i * 0.04 }}
              className="flex items-center justify-between rounded-input border border-rule bg-paper2 px-5 py-3"
            >
              <div className="flex items-center gap-3 min-w-0">
                <FileText className="h-4 w-4 text-brass shrink-0" />
                <div className="min-w-0">
                  <p className="text-sm text-ink font-medium truncate">
                    {ds.filename}
                  </p>
                  <p className="text-xs text-muted">
                    {ds.row_count?.toLocaleString() ?? "?"} rows
                  </p>
                </div>
              </div>
              <AnimatedButton
                variant="danger"
                onClick={() => handleDelete(ds.id)}
                className="shrink-0 ml-3"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </AnimatedButton>
            </motion.div>
          ))}
        </div>
      )}
    </div>
  );
}
