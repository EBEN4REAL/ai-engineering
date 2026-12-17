
import json

import pytest

from src.storyboard import StoryboardLoader


@pytest.fixture
def storyboard(tmp_path):

    images = tmp_path / "assets/images"

    images.mkdir(parents=True)

    image = images / "rome.jpg"

    image.write_bytes(b"test-image")

    data = {
        "title": "Ancient Rome",
        "scenes": [
            {
                "id": 1,
                "title": "Introduction",
                "narration": "Rome was an empire.",
                "image": "assets/images/rome.jpg",
                "animation": "zoom_in",
            }
        ],
    }

    storyboard_path = (
        tmp_path / "storyboard.json"
    )

    storyboard_path.write_text(
        json.dumps(data)
    )

    return tmp_path, storyboard_path, data


def test_load_valid_storyboard(storyboard):

    root, path, _ = storyboard

    loader = StoryboardLoader(root)

    documentary = loader.load(path)

    assert documentary.title == "Ancient Rome"

    assert len(documentary.scenes) == 1

    assert documentary.scenes[0].id == 1

    assert documentary.scenes[0].animation == "zoom_in"


def test_reject_empty_scenes(storyboard):

    root, path, data = storyboard

    data["scenes"] = []

    path.write_text(json.dumps(data))

    with pytest.raises(
        ValueError,
        match="at least one scene",
    ):
        StoryboardLoader(root).load(path)


def test_reject_invalid_animation(storyboard):

    root, path, data = storyboard

    data["scenes"][0]["animation"] = "invalid"

    path.write_text(json.dumps(data))

    with pytest.raises(
        ValueError,
        match="Invalid animation",
    ):
        StoryboardLoader(root).load(path)


def test_reject_duplicate_scene_ids(storyboard):

    root, path, data = storyboard

    data["scenes"].append(
        data["scenes"][0].copy()
    )

    path.write_text(json.dumps(data))

    with pytest.raises(
        ValueError,
        match="Duplicate scene ID",
    ):
        StoryboardLoader(root).load(path)


def test_reject_missing_image(storyboard):

    root, path, data = storyboard

    data["scenes"][0]["image"] = (
        "assets/images/missing.jpg"
    )

    path.write_text(json.dumps(data))

    with pytest.raises(FileNotFoundError):

        StoryboardLoader(root).load(path)


def test_reject_path_traversal(storyboard):

    root, path, data = storyboard

    data["scenes"][0]["image"] = (
        "../../private.jpg"
    )

    path.write_text(json.dumps(data))

    with pytest.raises(
        ValueError,
        match="inside assets/images",
    ):
        StoryboardLoader(root).load(path)

