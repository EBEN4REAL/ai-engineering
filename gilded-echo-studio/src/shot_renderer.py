
import math
import subprocess
import media_process

from pathlib import Path


class ShotRenderer:

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
    ):

        self.width = width
        self.height = height
        self.fps = fps

    @staticmethod
    def run(command: list[str]):

        media_process.run(
            command,
            check=True,
        )

    def render(
        self,
        image_path: Path,
        output_path: Path,
        frames: int,
        animation: str,
    ) -> Path:

        if frames < 1:
            raise ValueError(
                "Shot must have at least one frame"
            )

        steps = max(1, frames - 1)

        center_x = "iw/2-iw/zoom/2"
        center_y = "ih/2-ih/zoom/2"

        x = center_x
        y = center_y

        if animation == "zoom_in":

            zoom = f"1.02+0.13*on/{steps}"

        elif animation == "zoom_out":

            zoom = f"1.15-0.13*on/{steps}"

        elif animation == "pan_left":

            zoom = "1.15"
            x = (
                f"(iw-iw/zoom)"
                f"*(1-on/{steps})"
            )

        elif animation == "pan_right":

            zoom = "1.15"
            x = (
                f"(iw-iw/zoom)*on/{steps}"
            )

        else:

            zoom = "1"

        video_filter = (
            f"scale={self.width * 2}:"
            f"{self.height * 2}:"
            "force_original_aspect_ratio=increase,"
            f"crop={self.width * 2}:"
            f"{self.height * 2},"
            f"zoompan=z='{zoom}':"
            f"x='{x}':y='{y}':"
            f"d={frames}:"
            f"s={self.width}x{self.height}:"
            f"fps={self.fps},"
            "setsar=1"
        )

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-i", str(image_path),

            "-vf", video_filter,

            "-frames:v", str(frames),

            "-an",

            "-c:v", "libx264",

            "-preset", "veryfast",

            "-crf", "20",

            "-pix_fmt", "yuv420p",

            "-movflags", "+faststart",

            str(output_path),
        ]

        self.run(command)

        return output_path

    def concatenate(
        self,
        video_paths: list[Path],
        output_path: Path,
    ) -> Path:

        if not video_paths:
            raise ValueError("No shots to concatenate")

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        manifest = output_path.with_suffix(
            ".concat.txt"
        )

        lines = []

        for path in video_paths:

            escaped = str(
                path.resolve()
            ).replace("'", "'\\''")

            lines.append(
                f"file '{escaped}'"
            )

        manifest.write_text(
            "\n".join(lines) + "\n",
            encoding="utf-8",
        )

        command = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-f", "concat",
            "-safe", "0",

            "-i", str(manifest),

            "-c", "copy",

            "-movflags", "+faststart",

            str(output_path),
        ]

        self.run(command)

        return output_path
