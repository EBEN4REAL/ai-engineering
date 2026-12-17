
import math

from src.llm import LocalLLM

from src.prompts import (
    STORYBOARD_SYSTEM_PROMPT,
)

from src.generation_models import (
    DocumentaryOutline,
    ChapterScript,
    ShotPlan,
    DocumentaryScene,
    DocumentaryChapter,
    GeneratedDocumentary,
)


class StoryboardGenerator:

    WORDS_PER_MINUTE = 140

    AVERAGE_SHOT_SECONDS = 7

    def __init__(self, llm: LocalLLM):

        self.llm = llm

    def generate_shots(
        self,
        topic: str,
        narration: str,
    ) -> ShotPlan:

        words = len(narration.split())

        estimated_seconds = (
            words / self.WORDS_PER_MINUTE
        ) * 60

        shot_count = max(
            1,
            math.ceil(
                estimated_seconds
                / self.AVERAGE_SHOT_SECONDS
            ),
        )

        prompt = f"""
        Documentary topic:

        {topic}

        Narration:

        {narration}

        Estimated narration duration:

        {estimated_seconds:.1f} seconds

        Generate exactly {shot_count}
        distinct visual shots.

        Each shot should illustrate
        a specific part of the narration.

        Use historically relevant search
        queries for Wikimedia Commons.

        Prefer varied visual subjects,
        including maps, artifacts,
        portraits and historical artwork.

        Arrange shots in the same order
        as the narration.
        """

        for attempt in range(3):

            result = self.llm.generate_structured(
                system_prompt=STORYBOARD_SYSTEM_PROMPT,
                user_prompt=prompt,
                response_model=ShotPlan,
            )

            if len(result.shots) == shot_count:

                return result

            print(
                "Incorrect shot count. Retrying...",
                flush=True,
            )

        raise RuntimeError(
            "Could not generate the required "
            "number of visual shots"
        )

    def generate(
        self,
        topic: str,
        duration_minutes: int,
        outline: DocumentaryOutline,
        scripts: list[ChapterScript],
    ) -> GeneratedDocumentary:

        chapters = []

        scene_id = 1

        total_words = 0

        for chapter_index, script in enumerate(
            scripts,
            start=1,
        ):

            scenes = []

            for section in script.sections:

                narration = section.narration

                total_words += len(
                    narration.split()
                )

                print(
                    f"Generating visual shots "
                    f"for scene {scene_id}",
                    flush=True,
                )

                shot_plan = self.generate_shots(
                    topic=topic,
                    narration=narration,
                )

                scenes.append(
                    DocumentaryScene(
                        id=scene_id,
                        narration=narration,
                        shots=shot_plan.shots,
                    )
                )

                scene_id += 1

            chapters.append(
                DocumentaryChapter(
                    id=chapter_index,
                    title=script.title,
                    scenes=scenes,
                )
            )

        return GeneratedDocumentary(
            title=outline.title,
            topic=topic,
            target_duration_minutes=duration_minutes,
            total_words=total_words,
            estimated_duration_minutes=round(
                total_words
                / self.WORDS_PER_MINUTE,
                2,
            ),
            chapters=chapters,
        )
