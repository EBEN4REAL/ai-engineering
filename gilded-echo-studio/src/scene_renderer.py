
import math
import subprocess
import media_process

from pathlib import Path


class SceneRenderer:

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
    ):

        self.width = width
        self.height = height
        self.fps = fps

    def get_duration(self, media_path: Path) -> float:

        command = [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ]

        result = media_process.run(
            command,
            capture_output=True,
            text=True,
            check=True,
        )

        duration = float(result.stdout.strip())

        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Invalid media duration")

        return duration

    def build_animation_filter(
        self,
        animation: str,
        duration: float,
    ) -> str:

        frames = max(
            1,
            math.ceil(duration * self.fps),
        )

        steps = max(1, frames - 1)

        center_x = "iw/2-iw/zoom/2"
        center_y = "ih/2-ih/zoom/2"

        if animation == "zoom_in":

            zoom = f"1+0.15*on/{steps}"
            x = center_x
            y = center_y

        elif animation == "zoom_out":

            zoom = f"1.15-0.15*on/{steps}"
            x = center_x
            y = center_y

        elif animation == "pan_right":

            zoom = "1.2"
            x = f"(iw-iw/zoom)*on/{steps}"
            y = center_y

        elif animation == "pan_left":

            zoom = "1.2"
            x = f"(iw-iw/zoom)*(1-on/{steps})"
            y = center_y

        elif animation == "static":

            zoom = "1"
            x = "0"
            y = "0"

        else:
            raise ValueError(
                f"Unsupported animation: {animation}"
            )

        fade_duration = min(
            0.4,
            duration / 4,
        )

        fade_out_start = (
            duration - fade_duration
        )

        return (
            f"scale={self.width * 2}:{self.height * 2}:"
            "force_original_aspect_ratio=increase,"
            f"crop={self.width * 2}:{self.height * 2},"
            f"zoompan=z='{zoom}':"
            f"x='{x}':"
            f"y='{y}':"
            f"d={frames}:"
            f"s={self.width}x{self.height}:"
            f"fps={self.fps},"
            "setsar=1,"
            f"fade=t=in:st=0:d={fade_duration},"
            f"fade=t=out:st={fade_out_start}:"
            f"d={fade_duration}"
        )

    def render(
        self,
        image_path: Path,
        audio_path: Path,
        output_path: Path,
        animation: str = "zoom_in",
    ) -> Path:

        if not image_path.is_file():
            raise FileNotFoundError(image_path)

        if not audio_path.is_file():
            raise FileNotFoundError(audio_path)

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        duration = self.get_duration(audio_path)

        video_filter = self.build_animation_filter(
            animation=animation,
            duration=duration,
        )

        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-i", str(image_path),
            "-i", str(audio_path),

            "-vf", video_filter,

            "-map", "0:v:0",
            "-map", "1:a:0",

            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "20",

            "-pix_fmt", "yuv420p",

            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-ac", "2",

            "-shortest",
            "-movflags", "+faststart",

            str(output_path),
        ]

        media_process.run(
            command,
            check=True,
        )

        print(
            f"Rendered {output_path.name} "
            f"({duration:.2f} seconds)"
        )

        return output_path
