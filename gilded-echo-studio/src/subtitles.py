
from pathlib import Path
from faster_whisper import WhisperModel


class SubtitleGenerator:

    def __init__(self, model_size: str = "small.en"):
        from compliance.registry import check_model
        from compliance.provenance import runtime_use
        provider='whisper-small-en' if model_size=='small.en' else 'transcription-unconfigured'
        check_model(provider)
        runtime_use('model','faster-whisper/'+model_size,provider_id=provider,revision=None)
        self.model = WhisperModel(
            model_size,
            device="mps",
            compute_type="int8",
        )

    @staticmethod
    def format_timestamp(seconds: float) -> str:

        milliseconds = round(seconds * 1000)

        hours, remainder = divmod(
            milliseconds, 3_600_000
        )

        minutes, remainder = divmod(
            remainder, 60_000
        )

        secs, millis = divmod(
            remainder, 1000
        )

        return (
            f"{hours:02d}:{minutes:02d}:"
            f"{secs:02d},{millis:03d}"
        )

    def generate(
        self,
        media_path: Path,
        output_path: Path,
        max_words: int = 8,
    ) -> Path:

        segments, _ = self.model.transcribe(
            str(media_path),
            language="en",
            word_timestamps=True,
            beam_size=5,
        )

        captions = []
        current_words = []
        start = None
        end = None

        def flush():

            nonlocal current_words, start, end

            if current_words:

                captions.append(
                    (start, end, " ".join(current_words))
                )

            current_words = []
            start = None
            end = None

        for segment in segments:

            for word in segment.words or []:

                if word.start is None or word.end is None:
                    continue

                text = word.word.strip()

                if not text:
                    continue

                if (
                    current_words
                    and word.start - end > 0.6
                ):
                    flush()

                if start is None:
                    start = word.start

                end = word.end

                current_words.append(text)

                if (
                    len(current_words) >= max_words
                    or end - start >= 3.5
                    or text.endswith((".", "?", "!"))
                ):
                    flush()

        flush()

        if not captions:
            raise RuntimeError("No subtitles generated")

        blocks = []

        for index, (start, end, text) in enumerate(
            captions,
            start=1,
        ):

            blocks.append(
                f"{index}\n"
                f"{self.format_timestamp(start)} --> "
                f"{self.format_timestamp(end)}\n"
                f"{text}\n"
            )

        output_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        output_path.write_text(
            "\n".join(blocks),
            encoding="utf-8",
        )

        return output_path
