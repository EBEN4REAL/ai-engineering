
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


AnimationType = Literal[
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "static",
]

# A dataclass automatically generates common methods such as __init__() and __repr__().
@dataclass(frozen=True)
class Scene:

    id: int
    title: str
    narration: str
    image_path: Path
    animation: AnimationType


@dataclass(frozen=True)
class Documentary:

    title: str
    scenes: list[Scene]


@dataclass(frozen=True)
class RenderedScene:

    scene_id: int
    video_path: Path
    audio_path: Path
    duration: float
