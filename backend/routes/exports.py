import asyncio
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from db.database import get_session
from db.models import ExportedModel, TrainingJob
from routes.auth import TokenUser, get_current_user
from services.export_service import simulate_export

router = APIRouter(prefix="/exports", tags=["exports"])


class ExportRequest(BaseModel):
    training_job_id: int
    name: str
    format: str  # gguf | ollama | vllm | huggingface


class ExportOut(BaseModel):
    id: int
    training_job_id: int
    name: str
    format: str
    file_path: str
    created_at: str


def _export_out(e: ExportedModel) -> ExportOut:
    return ExportOut(
        id=e.id,  # type: ignore[arg-type]
        training_job_id=e.training_job_id,
        name=e.name,
        format=e.format,
        file_path=e.file_path,
        created_at=e.created_at.isoformat(),
    )


def _run_export(export_id: int, job_id: int, name: str, fmt: str) -> None:
    from db.database import engine

    path = simulate_export(job_id, name, fmt)
    with Session(engine) as session:
        export = session.get(ExportedModel, export_id)
        if export:
            export.file_path = path
            session.add(export)
            session.commit()


@router.post("/create", response_model=ExportOut)
async def create_export(
    req: ExportRequest,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
    _user: TokenUser = Depends(get_current_user),
):
    if req.format not in ("gguf", "ollama", "vllm", "huggingface"):
        raise HTTPException(400, f"unsupported format: {req.format}")

    job = session.get(TrainingJob, req.training_job_id)
    if not job:
        raise HTTPException(404, "training job not found")
    if job.status != "completed":
        raise HTTPException(400, f"training job is {job.status}, not completed")

    export = ExportedModel(
        training_job_id=req.training_job_id,
        name=req.name,
        format=req.format,
    )
    session.add(export)
    session.commit()
    session.refresh(export)

    background.add_task(
        asyncio.to_thread,
        _run_export,
        export.id,
        req.training_job_id,
        req.name,
        req.format,
    )

    return _export_out(export)


@router.get("", response_model=list[ExportOut])
async def list_exports(session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    exports = session.exec(
        select(ExportedModel).order_by(ExportedModel.created_at.desc())  # type: ignore[attr-defined]
    ).all()
    return [_export_out(e) for e in exports]
