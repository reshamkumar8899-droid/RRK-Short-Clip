"""Training manager: simulates training for MVP, real Unsloth code commented out."""

from __future__ import annotations

import asyncio
import json
import math
import random
import time
from datetime import datetime, timezone

from fastapi import WebSocket


class TrainingManager:
    _instance: TrainingManager | None = None

    def __new__(cls) -> TrainingManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._connections: dict[int, list[WebSocket]] = {}
            cls._instance._stop_flags: dict[int, bool] = {}
        return cls._instance

    async def connect(self, job_id: int, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.setdefault(job_id, []).append(ws)

    def disconnect(self, job_id: int, ws: WebSocket) -> None:
        conns = self._connections.get(job_id, [])
        if ws in conns:
            conns.remove(ws)

    async def broadcast(self, job_id: int, data: dict) -> None:
        dead: list[WebSocket] = []
        for ws in self._connections.get(job_id, []):
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(job_id, ws)

    def request_stop(self, job_id: int) -> None:
        self._stop_flags[job_id] = True

    def _should_stop(self, job_id: int) -> bool:
        return self._stop_flags.pop(job_id, False)

    # ------------------------------------------------------------------
    # Simulated training (no GPU required)
    # ------------------------------------------------------------------

    def simulate_training(self, job_id: int, config: dict, update_db) -> None:  # noqa: ANN001
        """Run in a thread via asyncio.to_thread — blocking is fine here."""
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(self._simulate(job_id, config, update_db))
        finally:
            loop.close()

    async def _simulate(self, job_id: int, config: dict, update_db) -> None:  # noqa: ANN001
        hp = config.get("hyperparameters", {})
        epochs = int(hp.get("epochs", 3))
        steps_per_epoch = 50
        total_steps = epochs * steps_per_epoch

        loss_history: list[float] = []
        base_loss = 2.5 + random.uniform(-0.3, 0.3)

        await self.broadcast(job_id, {
            "type": "status",
            "status": "running",
            "message": f"Starting training: {config.get('method', 'sft').upper()} on {config.get('base_model', 'unknown')}",
        })

        for step in range(1, total_steps + 1):
            if self._should_stop(job_id):
                update_db(job_id, "stopped", loss_history, {})
                await self.broadcast(job_id, {"type": "status", "status": "stopped", "message": "Training stopped by user"})
                return

            progress = step / total_steps
            epoch = math.ceil(step / steps_per_epoch)
            epoch_step = ((step - 1) % steps_per_epoch) + 1

            decay = base_loss * math.exp(-2.5 * progress)
            noise = random.gauss(0, 0.04 * (1 - progress * 0.7))
            loss = max(0.05, decay + noise)
            loss_history.append(round(loss, 4))

            await self.broadcast(job_id, {
                "type": "progress",
                "step": step,
                "total_steps": total_steps,
                "epoch": epoch,
                "total_epochs": epochs,
                "epoch_step": epoch_step,
                "steps_per_epoch": steps_per_epoch,
                "loss": round(loss, 4),
                "learning_rate": float(hp.get("learning_rate", 2e-4)) * (1 - progress),
                "progress": round(progress * 100, 1),
                "eta_seconds": max(0, int((total_steps - step) * 0.4)),
            })

            if epoch_step == steps_per_epoch:
                await self.broadcast(job_id, {
                    "type": "log",
                    "message": f"Epoch {epoch}/{epochs} completed — avg loss: {sum(loss_history[-steps_per_epoch:]) / steps_per_epoch:.4f}",
                })

            time.sleep(0.4)

        final_loss = loss_history[-1] if loss_history else 0.0
        metrics = {
            "final_loss": round(final_loss, 4),
            "best_loss": round(min(loss_history), 4),
            "total_steps": total_steps,
            "epochs_completed": epochs,
            "training_time_seconds": round(total_steps * 0.4, 1),
        }
        update_db(job_id, "completed", loss_history, metrics)
        await self.broadcast(job_id, {
            "type": "status",
            "status": "completed",
            "message": f"Training complete — final loss: {final_loss:.4f}",
            "metrics": metrics,
        })

    # ------------------------------------------------------------------
    # Real Unsloth training (requires GPU + uncommented deps)
    # ------------------------------------------------------------------
    #
    # def real_training(self, job_id: int, config: dict, update_db) -> None:
    #     """Full Unsloth fine-tuning — uncomment when running on a GPU machine."""
    #     from unsloth import FastLanguageModel
    #     from trl import SFTTrainer
    #     from transformers import TrainingArguments, TrainerCallback
    #     from datasets import load_dataset
    #
    #     hp = config.get("hyperparameters", {})
    #     model_name = config["base_model"]
    #
    #     # 1. Load the quantized model
    #     model, tokenizer = FastLanguageModel.from_pretrained(
    #         model_name=model_name,
    #         max_seq_length=int(hp.get("max_seq_length", 2048)),
    #         load_in_4bit=True,
    #     )
    #
    #     # 2. Apply LoRA adapters
    #     model = FastLanguageModel.get_peft_model(
    #         model,
    #         r=int(hp.get("lora_rank", 16)),
    #         target_modules=[
    #             "q_proj", "k_proj", "v_proj", "o_proj",
    #             "gate_proj", "up_proj", "down_proj",
    #         ],
    #         lora_alpha=int(hp.get("lora_alpha", 16)),
    #         lora_dropout=0,
    #         bias="none",
    #         use_gradient_checkpointing="unsloth",
    #     )
    #
    #     # 3. Load dataset
    #     dataset = load_dataset("json", data_files=config["dataset_path"], split="train")
    #
    #     # 4. WebSocket callback
    #     class WSCallback(TrainerCallback):
    #         def __init__(self, manager, job_id):
    #             self.manager = manager
    #             self.job_id = job_id
    #             self.loop = asyncio.new_event_loop()
    #
    #         def on_log(self, args, state, control, logs=None, **kwargs):
    #             data = {
    #                 "type": "progress",
    #                 "step": state.global_step,
    #                 "total_steps": state.max_steps,
    #                 "epoch": int(state.epoch or 0),
    #                 "loss": logs.get("loss", 0) if logs else 0,
    #                 "learning_rate": logs.get("learning_rate", 0) if logs else 0,
    #                 "progress": round((state.global_step / state.max_steps) * 100, 1),
    #             }
    #             self.loop.run_until_complete(self.manager.broadcast(self.job_id, data))
    #
    #     # 5. Train
    #     trainer = SFTTrainer(
    #         model=model,
    #         tokenizer=tokenizer,
    #         train_dataset=dataset,
    #         dataset_text_field="text",
    #         max_seq_length=int(hp.get("max_seq_length", 2048)),
    #         args=TrainingArguments(
    #             per_device_train_batch_size=int(hp.get("batch_size", 2)),
    #             gradient_accumulation_steps=4,
    #             warmup_steps=5,
    #             num_train_epochs=int(hp.get("epochs", 3)),
    #             learning_rate=float(hp.get("learning_rate", 2e-4)),
    #             fp16=True,
    #             logging_steps=1,
    #             output_dir="outputs",
    #             optim="adamw_8bit",
    #         ),
    #         callbacks=[WSCallback(self, job_id)],
    #     )
    #     trainer.train()
    #
    #     # 6. Save
    #     model.save_pretrained("lora_model")
    #     tokenizer.save_pretrained("lora_model")


manager = TrainingManager()
