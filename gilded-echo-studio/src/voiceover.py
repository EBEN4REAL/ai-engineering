
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro import KPipeline


class VoiceoverEngine:

    SAMPLE_RATE = 24000 # in Hz

    def __init__(
        self,
        language: str = "b",
        voice: str = "bm_george",
        speed: float = 0.95,
    ):
        self.voice = voice
        self.speed = speed

        self.pipeline = KPipeline(
            lang_code=language,
            device="mps",
        )

    def generate(
        self,
        text: str,
        output_path: str,
    ) -> Path:

        if not text.strip():
            raise ValueError("Narration cannot be empty")

        output = Path(output_path)

        output.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        audio_chunks = []

        generator = self.pipeline(
            text,
            voice=self.voice,
            speed=self.speed,
        )

        for index, (_, _, audio) in enumerate(generator):

            print(f"Generating audio chunk {index + 1}")

            audio_chunks.append(np.asarray(audio))

        if not audio_chunks:
            raise RuntimeError("No audio was generated")

        combined_audio = np.concatenate(
            audio_chunks
        )

        sf.write(
            str(output),
            combined_audio,
            self.SAMPLE_RATE,
        )

        duration = len(combined_audio) / self.SAMPLE_RATE

        print(f"Voiceover saved to: {output}")
        print(f"Duration: {duration:.2f} seconds")

        return output
