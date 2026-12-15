import asyncio
import json
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from db.database import get_session
from db.models import Dataset, TrainingJob
from routes.auth import TokenUser, get_current_user
from services.training_service import manager

router = APIRouter(prefix="/training", tags=["training"])


_ALLOWED_HP_KEYS = {"learning_rate", "epochs", "batch_size", "max_seq_length", "lora_rank", "lora_alpha"}


class TrainingConfig(BaseModel):
    base_model: str
    method: str  # sft | lora | qlora | dpo | grpo
    dataset_id: int
    hyperparameters: dict = {}

    def validated_hyperparameters(self) -> dict:
        cleaned = {}
        for k, v in self.hyperparameters.items():
            if k not in _ALLOWED_HP_KEYS:
                continue
            if not isinstance(v, (int, float)):
                continue
            cleaned[k] = v
        return cleaned


class JobOut(BaseModel):
    id: int
    status: str
    base_model: str
    method: str
    hyperparameters: dict
    dataset_id: int
    metrics: dict
    loss_history: list[float]
    started_at: str | None
    completed_at: str | None
    error_message: str | None


def _job_out(job: TrainingJob) -> JobOut:
    return JobOut(
        id=job.id,  # type: ignore[arg-type]
        status=job.status,
        base_model=job.base_model,
        method=job.method,
        hyperparameters=json.loads(job.hyperparameters),
        dataset_id=job.dataset_id,
        metrics=json.loads(job.metrics),
        loss_history=json.loads(job.loss_history),
        started_at=job.started_at.isoformat() if job.started_at else None,
        completed_at=job.completed_at.isoformat() if job.completed_at else None,
        error_message=job.error_message,
    )


def _update_db(job_id: int, status: str, loss_history: list[float], metrics: dict) -> None:
    from db.database import engine

    with Session(engine) as session:
        job = session.get(TrainingJob, job_id)
        if not job:
            return
        job.status = status
        job.loss_history = json.dumps(loss_history)
        job.metrics = json.dumps(metrics)
        if status in ("completed", "failed", "stopped"):
            job.completed_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()


@router.post("/start", response_model=JobOut)
async def start_training(
    config: TrainingConfig,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
    _user: TokenUser = Depends(get_current_user),
):
    if config.method not in ("sft", "lora", "qlora", "dpo", "grpo"):
        raise HTTPException(400, f"unsupported method: {config.method}")

    dataset = session.get(Dataset, config.dataset_id)
    if not dataset:
        raise HTTPException(404, "dataset not found")

    defaults = {
        "learning_rate": 2e-4,
        "epochs": 3,
        "batch_size": 2,
        "max_seq_length": 2048,
        "lora_rank": 16,
        "lora_alpha": 16,
    }
    defaults.update(config.validated_hyperparameters())

    job = TrainingJob(
        status="running",
        base_model=config.base_model,
        method=config.method,
        hyperparameters=json.dumps(defaults),
        dataset_id=config.dataset_id,
        started_at=datetime.now(timezone.utc),
    )
    session.add(job)
    session.commit()
    session.refresh(job)

    train_config = {
        "base_model": config.base_model,
        "method": config.method,
        "dataset_path": dataset.file_path,
        "hyperparameters": defaults,
    }
    background.add_task(
        asyncio.to_thread,
        manager.simulate_training,
        job.id,
        train_config,
        _update_db,
    )

    return _job_out(job)


@router.get("/status/{job_id}", response_model=JobOut)
async def training_status(job_id: int, session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    job = session.get(TrainingJob, job_id)
    if not job:
        raise HTTPException(404, "training job not found")
    return _job_out(job)


@router.post("/stop/{job_id}")
async def stop_training(job_id: int, session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    job = session.get(TrainingJob, job_id)
    if not job:
        raise HTTPException(404, "training job not found")
    if job.status != "running":
        raise HTTPException(400, f"job is {job.status}, not running")
    manager.request_stop(job_id)
    return {"message": "stop requested"}


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    jobs = session.exec(select(TrainingJob).order_by(TrainingJob.id.desc())).all()  # type: ignore[attr-defined]
    return [_job_out(j) for j in jobs]
