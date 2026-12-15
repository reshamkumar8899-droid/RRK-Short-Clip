from fastapi import APIRouter, Depends
from pydantic import BaseModel

from routes.auth import TokenUser, get_current_user

router = APIRouter(prefix="/models", tags=["models"])


class ModelInfo(BaseModel):
    id: str
    name: str
    family: str
    parameters: str
    description: str
    vram_estimate: str


AVAILABLE_MODELS: list[ModelInfo] = [
    # Llama family
    ModelInfo(
        id="unsloth/Llama-3.3-70B-Instruct-bnb-4bit",
        name="Llama 3.3 70B Instruct",
        family="Llama",
        parameters="70B",
        description="Meta's most capable open model, instruction-tuned. Ideal for complex reasoning and long-context tasks.",
        vram_estimate="~42 GB",
    ),
    ModelInfo(
        id="unsloth/Llama-3.1-8B-Instruct-bnb-4bit",
        name="Llama 3.1 8B Instruct",
        family="Llama",
        parameters="8B",
        description="Compact Llama variant, great for fast iteration and lower-resource fine-tuning.",
        vram_estimate="~6 GB",
    ),
    # Qwen family
    ModelInfo(
        id="unsloth/Qwen2.5-72B-Instruct-bnb-4bit",
        name="Qwen 2.5 72B Instruct",
        family="Qwen",
        parameters="72B",
        description="Alibaba's flagship multilingual model with strong coding and math capabilities.",
        vram_estimate="~44 GB",
    ),
    ModelInfo(
        id="unsloth/Qwen2.5-7B-Instruct-bnb-4bit",
        name="Qwen 2.5 7B Instruct",
        family="Qwen",
        parameters="7B",
        description="Lightweight Qwen model with excellent multilingual support.",
        vram_estimate="~5 GB",
    ),
    # Gemma family
    ModelInfo(
        id="unsloth/gemma-2-27b-it-bnb-4bit",
        name="Gemma 2 27B IT",
        family="Gemma",
        parameters="27B",
        description="Google's efficient mid-size model, optimized for instruction following.",
        vram_estimate="~18 GB",
    ),
    ModelInfo(
        id="unsloth/gemma-2-9b-it-bnb-4bit",
        name="Gemma 2 9B IT",
        family="Gemma",
        parameters="9B",
        description="Compact Gemma variant for quick experiments and prototyping.",
        vram_estimate="~7 GB",
    ),
    # Mistral family
    ModelInfo(
        id="unsloth/Mistral-Large-Instruct-2411-bnb-4bit",
        name="Mistral Large Instruct",
        family="Mistral",
        parameters="123B",
        description="Mistral AI's largest model, state-of-the-art reasoning and tool use.",
        vram_estimate="~72 GB",
    ),
    ModelInfo(
        id="unsloth/Mistral-7B-Instruct-v0.3-bnb-4bit",
        name="Mistral 7B Instruct v0.3",
        family="Mistral",
        parameters="7B",
        description="Fast, efficient 7B model with excellent quality-to-size ratio.",
        vram_estimate="~5 GB",
    ),
    # DeepSeek family
    ModelInfo(
        id="unsloth/DeepSeek-R1-Distill-Llama-70B-bnb-4bit",
        name="DeepSeek R1 Distill Llama 70B",
        family="DeepSeek",
        parameters="70B",
        description="DeepSeek's reasoning model distilled into Llama architecture. Strong chain-of-thought.",
        vram_estimate="~42 GB",
    ),
    ModelInfo(
        id="unsloth/DeepSeek-R1-Distill-Qwen-7B-bnb-4bit",
        name="DeepSeek R1 Distill Qwen 7B",
        family="DeepSeek",
        parameters="7B",
        description="Compact reasoning model, ideal for R1-style thinking on consumer GPUs.",
        vram_estimate="~5 GB",
    ),
]


@router.get("", response_model=list[ModelInfo])
async def list_models(_user: TokenUser = Depends(get_current_user)):
    return AVAILABLE_MODELS
