
import subprocess
import media_process
from pathlib import Path


class PostProduction:

    def add_music(
        self,
        video_path: Path,
        music_path: Path,
        output_path: Path,
        music_volume: float = 0.08,
    ) -> Path:

        if not video_path.is_file():
            raise FileNotFoundError(video_path)

        if not music_path.is_file():
            raise FileNotFoundError(music_path)

        if not 0 <= music_volume <= 1:
            raise ValueError("Invalid music volume")

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        audio_filter = (
            "[0:a]aresample=48000,"
            "aformat=channel_layouts=stereo[voice];"
            "[1:a]aresample=48000,"
            "aformat=channel_layouts=stereo,"
            f"volume={music_volume}[music];"
            "[voice][music]"
            "amix=inputs=2:duration=first:"
            "normalize=0,"
            "alimiter=limit=0.95:level=0[audio]"
        )

        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-i", str(video_path),
            "-stream_loop", "-1",
            "-i", str(music_path),
            "-filter_complex", audio_filter,
            "-map", "0:v:0",
            "-map", "[audio]",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path),
        ]

        media_process.run(
            command,
            check=True,
        )

        return output_path
