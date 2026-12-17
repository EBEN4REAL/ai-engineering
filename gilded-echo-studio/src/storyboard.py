
import json

from pathlib import Path
from typing import cast

from src.models import (
    Scene,
    Documentary,
    AnimationType,
)


class StoryboardLoader:

    VALID_ANIMATIONS = {
        "zoom_in",
        "zoom_out",
        "pan_left",
        "pan_right",
        "static",
    }

    def __init__(self, project_root: Path):

        self.project_root = project_root.resolve()

    def load(self, storyboard_path: Path) -> Documentary:

        if not storyboard_path.is_file():
            raise FileNotFoundError(storyboard_path)

        data = json.loads(
            storyboard_path.read_text(
                encoding="utf-8"
            )
        )

        if not isinstance(data, dict):
            raise ValueError("Storyboard must be an object")

        title = data.get("title")

        if not isinstance(title, str) or not title.strip():
            raise ValueError("Documentary title is required")

        raw_scenes = data.get("scenes")

        if not isinstance(raw_scenes, list) or not raw_scenes:
            raise ValueError(
                "Documentary must contain at least one scene"
            )

        scenes = []
        seen_ids = set()

        for item in raw_scenes:

            if not isinstance(item, dict):
                raise ValueError("Each scene must be an object")

            scene_id = item.get("id")

            if type(scene_id) is not int or scene_id <= 0:
                raise ValueError("Invalid scene ID")

            if scene_id in seen_ids:
                raise ValueError(
                    f"Duplicate scene ID: {scene_id}"
                )

            seen_ids.add(scene_id)

            scene_title = item.get("title")
            narration = item.get("narration")
            animation = item.get("animation", "zoom_in")
            image = item.get("image")

            if not isinstance(scene_title, str) or not scene_title.strip():
                raise ValueError(
                    f"Scene {scene_id} has no title"
                )

            if not isinstance(narration, str) or not narration.strip():
                raise ValueError(
                    f"Scene {scene_id} has no narration"
                )

            if not isinstance(animation, str) or animation not in self.VALID_ANIMATIONS:
                raise ValueError(
                    f"Invalid animation: {animation}"
                )

            if not isinstance(image, str) or not image.strip():
                raise ValueError(
                    f"Scene {scene_id} has no image"
                )

            image_path = (
                self.project_root / image
            ).resolve()

            images_root = (
                self.project_root / "assets/images"
            ).resolve()

            if not image_path.is_relative_to(images_root):
                raise ValueError(
                    "Image must be inside assets/images"
                )

            if not image_path.is_file():
                raise FileNotFoundError(image_path)

            scene = Scene(
                id=scene_id,
                title=scene_title,
                narration=narration,
                image_path=image_path,
                animation=cast(
                    AnimationType,
                    animation,
                ),
            )

            scenes.append(scene)

        return Documentary(
            title=title,
            scenes=scenes,
        )
