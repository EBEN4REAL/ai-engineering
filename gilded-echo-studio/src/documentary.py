
import subprocess
import media_process

from pathlib import Path

from src.models import (
    Documentary,
    RenderedScene,
)

from src.voiceover import VoiceoverEngine
from src.scene_renderer import SceneRenderer


class DocumentaryProducer:

    def __init__(
        self,
        voiceover: VoiceoverEngine,
        renderer: SceneRenderer,
        output_dir: Path,
    ):

        self.voiceover = voiceover
        self.renderer = renderer
        self.output_dir = output_dir.resolve()

        self.audio_dir = self.output_dir / "audio"
        self.scenes_dir = self.output_dir / "scenes"
        self.video_dir = self.output_dir / "video"

        for directory in [
            self.audio_dir,
            self.scenes_dir,
            self.video_dir,
        ]:
            directory.mkdir(
                parents=True,
                exist_ok=True,
            )

    def produce(
        self,
        documentary: Documentary,
    ) -> Path:

        rendered_scenes = []

        total = len(documentary.scenes)

        for index, scene in enumerate(
            documentary.scenes,
            start=1,
        ):
    
            print(
                f"\nProcessing scene "
                f"{index}/{total}: {scene.title}"
            )

            audio_path = (
                self.audio_dir /
                f"scene_{scene.id:03d}.wav"
            )

            video_path = (
                self.scenes_dir /
                f"scene_{scene.id:03d}.mp4"
            )

            self.voiceover.generate(
                text=scene.narration,
                output_path=str(audio_path),
            )

            self.renderer.render(
                image_path=scene.image_path,
                audio_path=audio_path,
                output_path=video_path,
                animation=scene.animation,
            )

            duration = self.renderer.get_duration(
                video_path
            )

            rendered_scenes.append(
                RenderedScene(
                    scene_id=scene.id,
                    video_path=video_path,
                    audio_path=audio_path,
                    duration=duration,
                )
            )

        final_path = self.concatenate(
            rendered_scenes
        )

        total_duration = self.renderer.get_duration(
            final_path
        )

        print("\nProduction completed")
        print(f"Title: {documentary.title}")
        print(f"Scenes: {len(rendered_scenes)}")
        print(f"Duration: {total_duration:.2f} seconds")
        print(f"Video: {final_path}")

        return final_path

    def concatenate(
        self,
        scenes: list[RenderedScene],
    ) -> Path:

        if not scenes:
            raise ValueError("No scenes to concatenate")

        manifest_path = (
            self.scenes_dir / "concat.txt"
        )

        manifest = []

        for scene in scenes:

            manifest.append(
                f"file '{scene.video_path.name}'"
            )

        manifest_path.write_text(
            "\n".join(manifest) + "\n",
            encoding="utf-8",
        )

        final_path = (
            self.video_dir / "documentary.mp4"
        )

        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-f", "concat",
            "-safe", "1",
            "-i", str(manifest_path),

            "-c", "copy",

            "-movflags", "+faststart",

            str(final_path),
        ]

        media_process.run(
            command,
            check=True,
        )

        return final_path
