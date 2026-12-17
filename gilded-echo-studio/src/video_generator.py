
import subprocess
import media_process
from pathlib import Path


class VideoGenerator:

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
    ):
        self.width = width
        self.height = height
        self.fps = fps

    def generate(
        self,
        image_path: str,
        audio_path: str,
        output_path: str,
    ) -> Path:

        image = Path(image_path)
        audio = Path(audio_path)
        output = Path(output_path)

        if not image.is_file():
            raise FileNotFoundError(image)

        if not audio.is_file():
            raise FileNotFoundError(audio)

        output.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        video_filter = (
            f"scale={self.width}:{self.height}:"
            "force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:"
            "(ow-iw)/2:(oh-ih)/2,"
            "setsar=1"
        )

        command = [
            "ffmpeg",
            "-y",
            "-loop", "1",
            "-i", str(image),
            "-i", str(audio),
            "-vf", video_filter,
            "-c:v", "libx264",
            "-preset", "fast",
            "-tune", "stillimage",
            "-c:a", "aac",
            "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            "-r", str(self.fps),
            "-shortest",
            "-movflags", "+faststart",
            str(output),
        ]

        media_process.run(
            command,
            check=True,
        )

        print(f"Video generated: {output}")

        return output


'''
Argument	Purpose
-loop 1	Continuously displays the source image
-i	Specifies an input file
scale	Resizes the image
pad	Preserves its aspect ratio without stretching
libx264	Encodes video using H.264
aac	Encodes narration audio
-r 30	Sets 30 frames per second
-shortest	Ends the video when the narration ends
+faststart	Optimizes MP4 playback over the internet
'''