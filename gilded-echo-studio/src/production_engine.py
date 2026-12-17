
import json
import math
import subprocess
import media_process

from pathlib import Path

import numpy as np
import soundfile as sf

from src.voiceover import VoiceoverEngine
from src.image_retriever import (
    HistoricalImageRetriever,
)
from src.shot_renderer import ShotRenderer
from src.generation_models import (
    GeneratedDocumentary,
)
from src.subtitles import SubtitleGenerator
from src.post_production import PostProduction


class ProductionEngine:

    def __init__(
        self,
        output_dir: Path,
        contact: str,
        preview: bool = False,
    ):

        self.output_dir = output_dir.resolve()

        self.output_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.audio_dir = self.output_dir / "audio"
        self.shots_dir = self.output_dir / "shots"

        self.audio_dir.mkdir(exist_ok=True)
        self.shots_dir.mkdir(exist_ok=True)

        self.voiceover = VoiceoverEngine(
            language="b",
            voice="bm_george",
            speed=0.95,
        )

        self.retriever = HistoricalImageRetriever(
            cache_dir=self.output_dir / "images",
            contact=contact,
        )

        self.renderer = ShotRenderer(
            width=1280 if preview else 1920,
            height=720 if preview else 1080,
            fps=30,
        )

    @staticmethod
    def run(command: list[str]):

        media_process.run(command, check=True)

    @staticmethod
    def duration(media_path: Path) -> float:

        result = media_process.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )

        return float(result.stdout.strip())

    def produce(
        self,
        storyboard: GeneratedDocumentary,
        music_path: Path | None = None,
        *,
        score_config: dict | bool | None = None,
    ) -> Path:

        if music_path is not None and not music_path.is_file():raise FileNotFoundError(music_path)
        music_script={'title':storyboard.title,'summary':storyboard.topic,'chapters':[
            {'title':chapter.title,'beats':[{'text':scene.narration} for scene in chapter.scenes]}
            for chapter in storyboard.chapters if chapter.scenes]}
        if score_config is not None:music_script['score']=score_config
        from production.music import validate as validate_music
        validate_music(music_script)

        rendered_shots = []
        audio_chunks = []
        credits = []

        total_shots = sum(
            len(scene.shots)
            for chapter in storyboard.chapters
            for scene in chapter.scenes
        )

        print(f"Total planned shots: {total_shots}")

        # Stage 1: Generate all narration first.

        scene_audio = []

        sample_rate = 24000
        chapter_offsets=[]
        narrated_samples=0

        for chapter in storyboard.chapters:

            print(f"\nCHAPTER: {chapter.title}")
            if chapter.scenes:chapter_offsets.append(narrated_samples/sample_rate)

            for scene in chapter.scenes:

                audio_path = (
                    self.audio_dir
                    / f"scene_{scene.id:04d}.wav"
                )

                self.voiceover.generate(
                    text=scene.narration,
                    output_path=str(audio_path),
                )

                audio, rate = sf.read(
                    audio_path,
                    dtype="float32",
                )

                if rate != sample_rate:
                    raise ValueError(
                        "Unexpected audio sample rate"
                    )

                if audio.ndim != 1:
                    raise ValueError(
                        "Expected mono narration"
                    )

                audio_chunks.append(audio)
                narrated_samples+=len(audio)

                scene_audio.append(
                    (scene, len(audio))
                )

        if not audio_chunks:
            raise RuntimeError(
                "No narration was generated"
            )

        narration = np.concatenate(audio_chunks)

        narration_path = (
            self.output_dir / "narration.wav"
        )

        sf.write(
            narration_path,
            narration,
            sample_rate,
        )

        narration_duration = (
            len(narration) / sample_rate
        )

        print(
            f"\nActual narration duration: "
            f"{narration_duration / 60:.2f} minutes"
        )

        if not 600 <= narration_duration <= 900:

            raise RuntimeError(
                "Narration falls outside 10-15 minutes. "
                "Adjust narration speed or script length "
                "before rendering."
            )

        # Stage 2: Retrieve and render visual shots.

        shot_number = 0
        cumulative_samples = 0
        previous_frame = 0

        for scene, sample_count in scene_audio:

            cumulative_samples += sample_count

            frame_boundary = math.ceil(
                cumulative_samples
                / sample_rate
                * self.renderer.fps
            )

            scene_frames = (
                frame_boundary - previous_frame
            )

            previous_frame = frame_boundary

            shot_count = len(scene.shots)

            if not shot_count:
                raise ValueError(
                    f"Scene {scene.id} has no shots"
                )

            frames_per_shot, remainder = divmod(
                scene_frames,
                shot_count,
            )

            if frames_per_shot < 1:
                raise ValueError(
                    "Too many shots for scene duration"
                )

            for index, shot in enumerate(
                scene.shots
            ):

                shot_number += 1

                frames = frames_per_shot + (
                    1 if index < remainder else 0
                )

                print(
                    f"\nRendering shot "
                    f"{shot_number}/{total_shots}",
                    flush=True,
                )

                asset = self.retriever.retrieve(
                    query=shot.search_query,
                    narration=scene.narration,
                )

                asset["scene_id"] = scene.id

                asset["shot_number"] = shot_number

                credits.append(asset)

                # Save credits incrementally.
                (
                    self.output_dir
                    / "image_credits.json"
                ).write_text(
                    json.dumps(
                        credits,
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

                shot_path = (
                    self.shots_dir
                    / f"shot_{shot_number:04d}.mp4"
                )

                self.renderer.render(
                    image_path=Path(
                        asset["local_path"]
                    ),
                    output_path=shot_path,
                    frames=frames,
                    animation=shot.animation,
                )

                rendered_shots.append(shot_path)

        # Stage 3: Combine visual shots.

        visuals = self.output_dir / "visuals.mp4"

        self.renderer.concatenate(
            rendered_shots,
            visuals,
        )

        # Stage 4: Combine visuals and narration.

        narrated_video = (
            self.output_dir / "narrated.mp4"
        )

        self.run([
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-i", str(visuals),
            "-i", str(narration_path),

            "-map", "0:v:0",
            "-map", "1:a:0",

            "-c:v", "copy",

            "-c:a", "aac",
            "-b:a", "192k",

            "-shortest",

            "-movflags", "+faststart",

            str(narrated_video),
        ])

        # Stage 5: Generate synchronized captions.

        subtitle_path = (
            self.output_dir / "documentary.srt"
        )

        print("\nGenerating subtitles...")

        subtitles = SubtitleGenerator()

        subtitles.generate(
            media_path=narration_path,
            output_path=subtitle_path,
        )

        # Stage 6: Add background music.

        source_video = narrated_video

        if music_path is None and score_config is not False:
            import score
            music_path=score.render(music_script,chapter_offsets,narration_duration,self.output_dir)

        if music_path and music_path.is_file():

            print("\nAdding background music...")

            mixed_video = (
                self.output_dir / "mixed.mp4"
            )

            PostProduction().add_music(
                video_path=narrated_video,
                music_path=music_path,
                output_path=mixed_video,
                music_volume=0.08,
            )

            source_video = mixed_video

        else:

            print(
                "\nBackground music disabled. "
                "Continuing with narration only."
            )

        # Stage 7: Burn in documentary captions.

        final_path = (
            self.output_dir / "documentary.mp4"
        )

        subtitle_filter = (
            "subtitles=documentary.srt:"
            "force_style='"
            "FontName=Arial,"
            "FontSize=22,"
            "PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,"
            "Bold=1,"
            "Outline=2,"
            "Shadow=1,"
            "Alignment=2,"
            "MarginV=25'"
        )

        media_process.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel", "error",

                "-i", str(source_video),

                "-vf", subtitle_filter,

                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "20",

                "-c:a", "copy",

                "-movflags", "+faststart",

                str(final_path),
            ],
            cwd=self.output_dir,
            check=True,
        )

        # Stage 8: Save production metadata.

        (
            self.output_dir / "storyboard.json"
        ).write_text(
            storyboard.model_dump_json(indent=2),
            encoding="utf-8",
        )

        final_duration = self.duration(final_path)

        if not 600 <= final_duration <= 900:

            raise RuntimeError(
                f"Unexpected final duration: "
                f"{final_duration:.2f} seconds"
            )

        print("\n" + "=" * 60)
        print("DOCUMENTARY PRODUCTION COMPLETED")
        print("=" * 60)
        print(f"Title: {storyboard.title}")
        print(f"Visual shots: {shot_number}")
        print(
            f"Duration: {final_duration / 60:.2f} minutes"
        )
        print(f"Video: {final_path}")
        print(f"Subtitles: {subtitle_path}")

        return final_path
