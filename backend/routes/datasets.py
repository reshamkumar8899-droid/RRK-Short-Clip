import csv
import io
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlmodel import Session, select

from config import settings
from db.database import get_session
from db.models import Dataset, TrainingJob
from routes.auth import TokenUser, get_current_user

router = APIRouter(prefix="/datasets", tags=["datasets"])


class DatasetOut(BaseModel):
    id: int
    name: str
    filename: str
    row_count: int
    created_at: str


class DatasetDetail(DatasetOut):
    sample_rows: list[dict]


def _count_rows(path: Path, suffix: str) -> tuple[int, list[dict]]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    rows: list[dict] = []
    if suffix == ".jsonl":
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    elif suffix == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            rows.append(dict(row))
    return len(rows), rows[:10]


@router.post("/upload", response_model=DatasetOut)
async def upload_dataset(
    file: UploadFile,
    session: Session = Depends(get_session),
    _user: TokenUser = Depends(get_current_user),
):
    if file.filename is None:
        raise HTTPException(400, "no file provided")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in (".jsonl", ".csv"):
        raise HTTPException(400, "only .jsonl and .csv files are accepted")

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(file.filename).stem
    safe_stem = "".join(c for c in stem if c.isalnum() or c in "-_ ")[:60]
    safe_name = f"{uuid.uuid4().hex[:12]}_{safe_stem}{suffix}"
    dest = upload_dir / safe_name

    contents = await file.read()
    if len(contents) > settings.max_upload_bytes:
        raise HTTPException(413, f"file exceeds {settings.max_upload_bytes // (1024 * 1024)} MB limit")
    dest.write_bytes(contents)

    row_count, _ = _count_rows(dest, suffix)
    if row_count == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "the file has no data rows")

    dataset = Dataset(
        name=Path(file.filename).stem,
        filename=file.filename,
        file_path=str(dest),
        row_count=row_count,
    )
    session.add(dataset)
    session.commit()
    session.refresh(dataset)
    return DatasetOut(
        id=dataset.id,  # type: ignore[arg-type]
        name=dataset.name,
        filename=dataset.filename,
        row_count=dataset.row_count,
        created_at=dataset.created_at.isoformat(),
    )


@router.get("", response_model=list[DatasetOut])
async def list_datasets(session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    datasets = session.exec(select(Dataset).order_by(Dataset.created_at.desc())).all()  # type: ignore[attr-defined]
    return [
        DatasetOut(
            id=d.id,  # type: ignore[arg-type]
            name=d.name,
            filename=d.filename,
            row_count=d.row_count,
            created_at=d.created_at.isoformat(),
        )
        for d in datasets
    ]


@router.get("/{dataset_id}", response_model=DatasetDetail)
async def get_dataset(dataset_id: int, session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    dataset = session.get(Dataset, dataset_id)
    if not dataset:
        raise HTTPException(404, "dataset not found")
    path = Path(dataset.file_path)
    suffix = path.suffix.lower()
    sample: list[dict] = []
    if path.exists():
        _, sample = _count_rows(path, suffix)
    return DatasetDetail(
        id=dataset.id,  # type: ignore[arg-type]
        name=dataset.name,
        filename=dataset.filename,
        row_count=dataset.row_count,
        created_at=dataset.created_at.isoformat(),
        sample_rows=sample,
    )


@router.delete("/{dataset_id}")
def delete_dataset(dataset_id: int, session: Session = Depends(get_session), _user: TokenUser = Depends(get_current_user)):
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(404, "dataset not found")
    if session.exec(select(TrainingJob.id).where(TrainingJob.dataset_id == dataset_id)).first() is not None:
        raise HTTPException(409, "This dataset is referenced by a training job.")
    path = Path(dataset.file_path).resolve()
    if path.parent != Path(settings.upload_dir).resolve():
        raise HTTPException(409, "Dataset file is outside the upload directory.")
    session.delete(dataset)
    session.commit()
    path.unlink(missing_ok=True)
    return {"deleted": dataset_id}
