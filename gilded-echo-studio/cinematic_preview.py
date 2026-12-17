
import json
import math
import argparse
import subprocess
import media_process

from pathlib import Path

from src.image_retriever import (
    HistoricalImageRetriever,
)

from src.image_composer import ImageComposer

from src.shot_renderer import ShotRenderer

from src.scene_renderer import SceneRenderer

from src.subtitles import SubtitleGenerator

from src.post_production import PostProduction


def run(command):

    media_process.run(
        command,
        check=True,
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--contact",
        required=True,
    )

    parser.add_argument(
        "--seconds",
        type=int,
        default=60,
    )

    args = parser.parse_args()

    if not 15 <= args.seconds <= 120:

        parser.error(
            "Preview must be between 15 and 120 seconds"
        )

    project = Path(
        __file__
    ).resolve().parent

    slug = "why-the-roman-empire-really-fell"

    original = (
        project
        / "output/productions"
        / slug
    )

    preview = (
        original / "quality_preview"
    )

    preview.mkdir(
        parents=True,
        exist_ok=True,
    )

    storyboard = json.loads(
        (
            project
            / "output/storyboards"
            / f"{slug}.json"
        ).read_text(
            encoding="utf-8"
        )
    )

    old_credits = json.loads(
        (original / "image_credits.json").read_text(
            encoding="utf-8"
        )
    )

    credits_by_shot = {
        item["shot_number"]: item
        for item in old_credits
    }

    retriever = HistoricalImageRetriever(
        cache_dir=original / "images",
        contact=args.contact,
    )

    composer = ImageComposer(
        width=1280,
        height=720,
    )

    renderer = ShotRenderer(
        width=1280,
        height=720,
        fps=30,
    )

    duration_reader = SceneRenderer()

    video_paths = []

    preview_credits = []

    elapsed_frames = 0

    target_frames = args.seconds * 30

    cumulative_duration = 0

    previous_boundary = 0

    shot_number = 0

    for chapter in storyboard["chapters"]:

        for scene in chapter["scenes"]:

            if elapsed_frames >= target_frames:
                break

            audio_path = (
                original / "audio"
                / f"scene_{scene['id']:04d}.wav"
            )

            audio_duration = (
                duration_reader.get_duration(
                    audio_path
                )
            )

            cumulative_duration += audio_duration

            boundary = math.ceil(
                cumulative_duration * 30
            )

            scene_frames = (
                boundary - previous_boundary
            )

            previous_boundary = boundary

            shots = scene["shots"]

            frames_each, remainder = divmod(
                scene_frames,
                len(shots),
            )

            for index, shot in enumerate(shots):

                if elapsed_frames >= target_frames:
                    break

                shot_number += 1

                frames = frames_each + (
                    1 if index < remainder else 0
                )

                frames = min(
                    frames,
                    target_frames - elapsed_frames,
                )

                print(
                    f"\nPREVIEW SHOT {shot_number}",
                    flush=True,
                )

                asset = credits_by_shot.get(
                    shot_number
                )

                accepted = False

                if asset:

                    path = Path(
                        asset["local_path"]
                    )

                    if path.is_file():

                        assessment = (
                            retriever.evaluator.evaluate(
                                image_path=path,
                                narration=scene["narration"],
                                search_query=shot["search_query"],
                            )
                        )

                        accepted = (
                            retriever.evaluator.is_acceptable(
                                assessment
                            )
                        )

                        if accepted:

                            asset = {
                                **asset,
                                "visual_assessment":
                                    assessment.model_dump(),
                            }

                            retriever.used_images.add(
                                asset["original_url"]
                            )

                if not accepted:

                    asset = retriever.retrieve(
                        query=shot["search_query"],
                        narration=scene["narration"],
                    )

                composed_path = (
                    preview
                    / "composed"
                    / f"shot_{shot_number:04d}.jpg"
                )

                composer.compose(
                    source_path=Path(
                        asset["local_path"]
                    ),
                    output_path=composed_path,
                )

                video_path = (
                    preview
                    / "shots"
                    / f"shot_{shot_number:04d}.mp4"
                )

                animation = (
                    "static"
                    if shot["visual_type"] in {
                        "historical_map",
                        "manuscript",
                    }
                    else shot["animation"]
                )

                renderer.render(
                    image_path=composed_path,
                    output_path=video_path,
                    frames=frames,
                    animation=animation,
                )

                video_paths.append(video_path)

                preview_credits.append({
                    **asset,
                    "shot_number": shot_number,
                    "scene_id": scene["id"],
                })

                elapsed_frames += frames

        if elapsed_frames >= target_frames:
            break

    if not video_paths:

        raise RuntimeError(
            "No preview shots generated"
        )

    visuals = preview / "visuals.mp4"

    renderer.concatenate(
        video_paths,
        visuals,
    )

    narration = preview / "narration.wav"

    actual_duration = elapsed_frames / 30

    run([
        "ffmpeg",
        "-y",
        "-i", str(original / "narration.wav"),
        "-t", str(actual_duration),
        "-c:a", "pcm_s16le",
        str(narration),
    ])

    narrated = preview / "narrated.mp4"

    run([
        "ffmpeg",
        "-y",
        "-i", str(visuals),
        "-i", str(narration),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        str(narrated),
    ])

    subtitles = preview / "preview.srt"

    SubtitleGenerator().generate(
        media_path=narration,
        output_path=subtitles,
    )

    music = (
        project / "assets/music/documentary.mp3"
    )

    source = narrated

    if music.is_file():

        mixed = preview / "mixed.mp4"

        PostProduction().add_music(
            video_path=narrated,
            music_path=music,
            output_path=mixed,
        )

        source = mixed

    final = preview / "preview.mp4"

    # Use selectable subtitles by default.
    # This avoids the earlier libass failure.

    run([
        "ffmpeg",
        "-y",
        "-i", str(source),
        "-i", str(subtitles),
        "-map", "0:v:0",
        "-map", "0:a:0",
        "-map", "1:0",
        "-c:v", "copy",
        "-c:a", "copy",
        "-c:s", "mov_text",
        "-metadata:s:s:0", "language=eng",
        "-movflags", "+faststart",
        str(final),
    ])

    (preview / "image_credits.json").write_text(
        json.dumps(
            preview_credits,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print("\nQUALITY PREVIEW COMPLETE")

    print(f"Duration: {actual_duration:.2f} seconds")

    print(f"Video: {final}")


if __name__ == "__main__":
    main()
