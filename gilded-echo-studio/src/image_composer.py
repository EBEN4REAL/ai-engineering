
from pathlib import Path

from PIL import (
    Image,
    ImageOps,
    ImageFilter,
    ImageEnhance,
)


class ImageComposer:

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
    ):

        self.width = width
        self.height = height

    def compose(
        self,
        source_path: Path,
        output_path: Path,
    ) -> Path:

        with Image.open(source_path) as source:

            image = ImageOps.exif_transpose(
                source
            ).convert("RGB")

        target = (
            self.width,
            self.height,
        )

        background = ImageOps.fit(
            image,
            target,
            method=Image.Resampling.LANCZOS,
        )

        background = background.filter(
            ImageFilter.GaussianBlur(radius=45)
        )

        background = ImageEnhance.Brightness(
            background
        ).enhance(0.35)

        foreground = ImageOps.contain(
            image,
            (
                int(self.width * 0.98),
                int(self.height * 0.98),
            ),
            method=Image.Resampling.LANCZOS,
        )

        x = (
            self.width - foreground.width
        ) // 2

        y = (
            self.height - foreground.height
        ) // 2

        background.paste(
            foreground,
            (x, y),
        )

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        background.save(
            output_path,
            format="JPEG",
            quality=95,
        )

        return output_path
