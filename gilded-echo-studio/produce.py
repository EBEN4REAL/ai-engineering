
import argparse

from pathlib import Path

from src.generation_models import (
    GeneratedDocumentary,
)

from src.production_engine import (
    ProductionEngine,
)


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Gilded Echo Studio "
            "Full Documentary Production"
        )
    )

    parser.add_argument(
        "--storyboard",
        required=True,
        help="Generated documentary storyboard",
    )

    parser.add_argument(
        "--contact",
        required=True,
        help="Contact email for Wikimedia API requests",
    )

    parser.add_argument(
        "--preview",
        action="store_true",
    )

    parser.add_argument(
        "--music",
        default="assets/music/documentary.mp3",
    )

    args = parser.parse_args()

    root = Path(__file__).resolve().parent

    storyboard_path = (
        root / args.storyboard
    ).resolve()

    if not storyboard_path.is_file():

        parser.error(
            f"Storyboard not found: {storyboard_path}"
        )

    storyboard = (
        GeneratedDocumentary.model_validate_json(
            storyboard_path.read_text(
                encoding="utf-8"
            )
        )
    )

    production_name = storyboard_path.stem

    if args.preview:
        production_name += "-preview"

    output_dir = (
        root
        / "output"
        / "productions"
        / production_name
    )

    music_path = (
        root / args.music
    ).resolve()

    print("=" * 60)
    print("GILDED ECHO STUDIO")
    print("=" * 60)

    print(f"Title: {storyboard.title}")
    print(f"Words: {storyboard.total_words}")

    print(
        f"Estimated duration: "
        f"{storyboard.estimated_duration_minutes} "
        "minutes"
    )

    engine = ProductionEngine(
        output_dir=output_dir,
        contact=args.contact,
        preview=args.preview,
    )

    engine.produce(
        storyboard=storyboard,
        music_path=music_path,
    )


if __name__ == "__main__":

    main()
