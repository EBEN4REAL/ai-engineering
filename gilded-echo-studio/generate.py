
import argparse
import json
import re

from pathlib import Path

from src.llm import LocalLLM

from src.script_generator import (
    ScriptGenerator,
)

from src.storyboard_generator import (
    StoryboardGenerator,
)


def slugify(value: str) -> str:

    value = value.lower().strip()

    value = re.sub(
        r"[^a-z0-9]+",
        "-",
        value,
    )

    return value.strip("-") or "documentary"


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Gilded Echo Studio "
            "Documentary Generator"
        )
    )

    parser.add_argument(
        "--topic",
        required=True,
        help="Historical documentary topic",
    )

    parser.add_argument(
        "--duration",
        type=int,
        default=12,
        help="Target duration in minutes",
    )

    parser.add_argument(
        "--model",
        default="qwen3:8b",
        help="Local Ollama model",
    )

    parser.add_argument(
        "--script-only",
        action="store_true",
        help="Generate narration without visual shots",
    )

    args = parser.parse_args()

    if not args.topic.strip():

        parser.error("Topic cannot be empty")

    if not 10 <= args.duration <= 15:

        parser.error(
            "Duration must be between "
            "10 and 15 minutes"
        )

    root = Path(
        __file__
    ).resolve().parent

    scripts_dir = (
        root / "output" / "scripts"
    )

    storyboards_dir = (
        root / "output" / "storyboards"
    )

    scripts_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    storyboards_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    slug = slugify(args.topic)

    print("=" * 60)

    print("GILDED ECHO STUDIO")

    print("=" * 60)

    print(f"Topic: {args.topic}")

    print(f"Duration: {args.duration} minutes")

    print(f"Model: {args.model}")

    llm = LocalLLM(
        model=args.model,
    )

    script_generator = ScriptGenerator(
        llm=llm,
        checkpoint_dir=(
            root / "output" / "checkpoints" / slug
        ),
    )

    print("\nGenerating documentary script...")

    outline, scripts = (
        script_generator.generate(
            topic=args.topic,
            duration_minutes=args.duration,
        )
    )

    narration = "\n\n".join(
        section.narration
        for chapter in scripts
        for section in chapter.sections
    )

    narration_path = (
        scripts_dir / f"{slug}.txt"
    )

    narration_path.write_text(
        narration,
        encoding="utf-8",
    )

    script_path = (
        scripts_dir / f"{slug}.json"
    )

    script_path.write_text(
        json.dumps(
            {
                "outline": outline.model_dump(),
                "chapters": [
                    chapter.model_dump()
                    for chapter in scripts
                ],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    word_count = len(narration.split())

    print(f"\nScript saved: {narration_path}")

    print(f"Total words: {word_count}")

    print(
        f"Estimated duration: "
        f"{word_count / 140:.2f} minutes"
    )

    if args.script_only:

        return

    print("\nGenerating visual storyboard...")

    storyboard_generator = (
        StoryboardGenerator(llm)
    )

    documentary = storyboard_generator.generate(
        topic=args.topic,
        duration_minutes=args.duration,
        outline=outline,
        scripts=scripts,
    )

    storyboard_path = (
        storyboards_dir / f"{slug}.json"
    )

    storyboard_path.write_text(
        documentary.model_dump_json(
            indent=2
        ),
        encoding="utf-8",
    )

    total_scenes = sum(
        len(chapter.scenes)
        for chapter in documentary.chapters
    )

    total_shots = sum(
        len(scene.shots)
        for chapter in documentary.chapters
        for scene in chapter.scenes
    )

    print("\n" + "=" * 60)

    print("DOCUMENTARY GENERATION COMPLETED")

    print("=" * 60)

    print(f"Title: {documentary.title}")

    print(
        f"Chapters: {len(documentary.chapters)}"
    )

    print(f"Narration scenes: {total_scenes}")

    print(f"Visual shots: {total_shots}")

    print(f"Words: {documentary.total_words}")

    print(
        f"Estimated duration: "
        f"{documentary.estimated_duration_minutes}"
        " minutes"
    )

    print(f"Narration: {narration_path}")

    print(f"Storyboard: {storyboard_path}")


if __name__ == "__main__":

    main()
