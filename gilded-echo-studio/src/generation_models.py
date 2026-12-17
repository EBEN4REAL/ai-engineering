
from typing import Literal

from pydantic import BaseModel, Field


class ChapterOutline(BaseModel):

    title: str

    summary: str


class DocumentaryOutline(BaseModel):

    title: str

    chapters: list[ChapterOutline] = Field(
        min_length=4,
        max_length=10,
    )


class NarrationSection(BaseModel):

    narration: str = Field(min_length=10)


class ChapterScript(BaseModel):

    title: str

    sections: list[NarrationSection] = Field(
        min_length=1
    )


class VisualShot(BaseModel):

    search_query: str = Field(min_length=3)

    description: str

    visual_type: Literal[
        "historical_painting",
        "historical_map",
        "artifact",
        "portrait",
        "architecture",
        "landscape",
        "manuscript",
    ]

    animation: Literal[
        "zoom_in",
        "zoom_out",
        "pan_left",
        "pan_right",
        "static",
    ]


class ShotPlan(BaseModel):

    shots: list[VisualShot] = Field(
        min_length=1
    )


class DocumentaryScene(BaseModel):

    id: int

    narration: str

    shots: list[VisualShot]


class DocumentaryChapter(BaseModel):

    id: int

    title: str

    scenes: list[DocumentaryScene]


class GeneratedDocumentary(BaseModel):

    title: str

    topic: str

    target_duration_minutes: int

    total_words: int

    estimated_duration_minutes: float

    chapters: list[DocumentaryChapter]
