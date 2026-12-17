
from pathlib import Path

from src.subtitles import SubtitleGenerator
from src.post_production import PostProduction


def main():

    video = Path(
        "output/video/documentary.mp4"
    )

    subtitles = Path(
        "output/video/documentary.srt"
    )

    music = Path(
        "assets/music/documentary.mp3"
    )

    final_video = Path(
        "output/video/documentary_final.mp4"
    )

    print("Generating synchronized subtitles...")

    subtitle_generator = SubtitleGenerator()

    subtitle_generator.generate(
        media_path=video,
        output_path=subtitles,
    )

    print("Adding cinematic background music...")

    post_production = PostProduction()

    post_production.add_music(
        video_path=video,
        music_path=music,
        output_path=final_video,
    )

    print("Post-production completed")
    print(f"Video: {final_video}")
    print(f"Subtitles: {subtitles}")


if __name__ == "__main__":
    main()
