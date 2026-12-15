from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    username: str = Field(unique=True, index=True)
    hashed_password: str


class Dataset(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    filename: str
    file_path: str
    row_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TrainingJob(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    status: str = Field(default="pending")  # pending | running | completed | failed | stopped
    base_model: str
    method: str  # sft | lora | qlora | dpo | grpo
    hyperparameters: str = "{}"  # JSON string
    dataset_id: int = Field(foreign_key="dataset.id")
    metrics: str = "{}"  # JSON string
    loss_history: str = "[]"  # JSON list
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None


class ExportedModel(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    training_job_id: int = Field(foreign_key="trainingjob.id")
    name: str
    format: str  # gguf | ollama | vllm | huggingface
    file_path: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
