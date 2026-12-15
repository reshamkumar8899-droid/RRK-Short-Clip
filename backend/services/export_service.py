"""Export service: simulated for MVP, real Unsloth export commented out."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from config import settings


def simulate_export(job_id: int, name: str, fmt: str) -> str:
    """Pretend to export a model. Returns a fake file path."""
    out_dir = Path(settings.models_dir) / f"job_{job_id}"
    out_dir.mkdir(parents=True, exist_ok=True)

    extensions = {
        "gguf": ".gguf",
        "ollama": ".modelfile",
        "vllm": "",
        "huggingface": "",
    }
    suffix = extensions.get(fmt, "")
    out_path = out_dir / f"{uuid.uuid4().hex}{suffix}"

    time.sleep(2)
    out_path.write_text(f"# Simulated {fmt} export for training job {job_id}\n")
    return str(out_path)


# ------------------------------------------------------------------
# Real Unsloth export (requires GPU + trained model)
# ------------------------------------------------------------------
#
# def real_export_gguf(model_dir: str, output_path: str, quantization: str = "q4_k_m"):
#     """Export a fine-tuned model to GGUF format."""
#     from unsloth import FastLanguageModel
#
#     model, tokenizer = FastLanguageModel.from_pretrained(
#         model_name=model_dir,
#         max_seq_length=2048,
#         load_in_4bit=True,
#     )
#     model.save_pretrained_gguf(
#         output_path,
#         tokenizer,
#         quantization_method=quantization,
#     )
#
#
# def real_push_to_hub(model_dir: str, repo_id: str, token: str):
#     """Push a fine-tuned model to HuggingFace Hub."""
#     from unsloth import FastLanguageModel
#
#     model, tokenizer = FastLanguageModel.from_pretrained(
#         model_name=model_dir,
#         max_seq_length=2048,
#         load_in_4bit=True,
#     )
#     model.push_to_hub(repo_id, token=token)
#     tokenizer.push_to_hub(repo_id, token=token)
