import { useCallback, useState } from "react";
import { useDropzone } from "react-dropzone";
import { Upload, FileText, CheckCircle } from "lucide-react";

interface Props {
  onUpload: (file: File) => Promise<void>;
}

export default function FileUpload({ onUpload }: Props) {
  const [uploading, setUploading] = useState(false);
  const [done, setDone] = useState(false);

  const onDrop = useCallback(
    async (accepted: File[]) => {
      const file = accepted[0];
      if (!file) return;
      setUploading(true);
      setDone(false);
      try {
        await onUpload(file);
        setDone(true);
        setTimeout(() => setDone(false), 3000);
      } finally {
        setUploading(false);
      }
    },
    [onUpload]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      "application/json": [".jsonl"],
      "text/csv": [".csv"],
    },
    maxFiles: 1,
    disabled: uploading,
  });

  return (
    <div
      {...getRootProps()}
      className={`cursor-pointer rounded-card border border-dashed p-10 text-center transition-colors ${
        isDragActive
          ? "border-brass bg-paper3"
          : "border-rule2 bg-paper hover:border-brass/60"
      } ${uploading ? "opacity-60 pointer-events-none" : ""}`}
    >
      <input {...getInputProps()} />
      <div className="flex flex-col items-center gap-3">
        {done ? (
          <CheckCircle className="h-10 w-10 text-ok" />
        ) : uploading ? (
          <div className="h-10 w-10 rounded-full border-2 border-brass border-t-transparent animate-spin" />
        ) : isDragActive ? (
          <FileText className="h-10 w-10 text-brass" />
        ) : (
          <Upload className="h-10 w-10 text-muted" />
        )}
        <div>
          <p className="text-sm font-medium text-ink lowercase">
            {done
              ? "upload complete"
              : uploading
              ? "uploading…"
              : isDragActive
              ? "drop the file here"
              : "drag & drop a clip dataset"}
          </p>
          <p className="text-xs text-muted mt-1 lowercase">jsonl or csv format</p>
        </div>
      </div>
    </div>
  );
}
