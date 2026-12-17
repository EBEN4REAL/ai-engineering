
import argparse

from pathlib import Path

from src.voiceover import VoiceoverEngine
from src.storyboard import StoryboardLoader
from src.scene_renderer import SceneRenderer
from src.documentary import DocumentaryProducer


def main():

    parser = argparse.ArgumentParser(
        description="Gilded Echo Studio"
    )

    parser.add_argument(
        "--storyboard",
        default="storyboards/rome.json",
        help="Path to documentary storyboard",
    )

    parser.add_argument(
        "--preview",
        action="store_true",
        help="Render a lower-resolution preview",
    )

    args = parser.parse_args()

    project_root = Path(
        __file__
    ).resolve().parent

    loader = StoryboardLoader(
        project_root=project_root,
    )

    documentary = loader.load(
        project_root / args.storyboard
    )

    voiceover = VoiceoverEngine(
        language="b",
        voice="bm_george",
        speed=0.95,
    )

    width = 1280 if args.preview else 1920
    height = 720 if args.preview else 1080

    renderer = SceneRenderer(
        width=width,
        height=height,
        fps=30,
    )

    producer = DocumentaryProducer(
        voiceover=voiceover,
        renderer=renderer,
        output_dir=project_root / "output",
    )

    producer.produce(documentary)


if __name__ == "__main__":
    main()
