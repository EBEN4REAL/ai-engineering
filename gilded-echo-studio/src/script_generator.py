
import math
import json

from pathlib import Path

from src.llm import LocalLLM

from src.generation_models import (
    DocumentaryOutline,
    ChapterScript,
)

from src.prompts import HISTORIAN_SYSTEM_PROMPT


class ScriptGenerator:

    WORDS_PER_MINUTE = 140

    MAX_EXPANSION_ATTEMPTS = 4

    def __init__(
        self,
        llm: LocalLLM,
        checkpoint_dir: Path | None = None,
    ):

        self.llm = llm
        self.checkpoint_dir = checkpoint_dir

        if self.checkpoint_dir:
            self.checkpoint_dir.mkdir(
                parents=True,
                exist_ok=True,
            )

    @staticmethod
    def count_words(
        chapter: ChapterScript,
    ) -> int:

        return sum(
            len(section.narration.split())
            for section in chapter.sections
        )

    @staticmethod
    def get_narration(
        chapter: ChapterScript,
    ) -> str:

        return "\n\n".join(
            section.narration
            for section in chapter.sections
        )

    def generate_outline(
        self,
        topic: str,
        duration_minutes: int,
    ) -> DocumentaryOutline:

        target_words = (
            duration_minutes
            * self.WORDS_PER_MINUTE
        )

        chapter_count = max(
            5,
            min(
                8,
                round(duration_minutes / 2),
            ),
        )

        prompt = f"""
Create a cinematic historical documentary outline.

Topic: {topic}

Target duration: {duration_minutes} minutes

Total target words: {target_words}

Create exactly {chapter_count} chapters.

Requirements:

- Begin with a compelling opening hook.
- Develop the historical story logically.
- Explain causes and consequences.
- Avoid overlapping chapter topics.
- End with a memorable conclusion.
- Include a summary for every chapter.
"""

        outline = self.llm.generate_structured(
            system_prompt=HISTORIAN_SYSTEM_PROMPT,
            user_prompt=prompt,
            response_model=DocumentaryOutline,
        )

        return outline

    def generate_initial_chapter(
        self,
        topic: str,
        outline: DocumentaryOutline,
        chapter_index: int,
        target_words: int,
        previous_context: str = "",
    ) -> ChapterScript:

        chapter = outline.chapters[chapter_index]

        full_plan = "\n".join(
            f"{index + 1}. {item.title}: "
            f"{item.summary}"
            for index, item in enumerate(
                outline.chapters
            )
        )

        section_count = max(
            4,
            math.ceil(target_words / 45),
        )

        prompt = f"""
Documentary topic:
{topic}

Full documentary plan:
{full_plan}

Current chapter:
{chapter.title}

Chapter summary:
{chapter.summary}

Previous chapter ending:
{previous_context or "Opening chapter"}

Write the actual spoken narration for this chapter.

STRUCTURE:

- Generate approximately {section_count} sections.
- Each section should contain 40 to 55 words.
- Aim for a total of {target_words} words.
- Develop historical details thoroughly.
- Explain causes, consequences and context.
- Use natural documentary storytelling.
- Maintain continuity between sections.

Do not include production notes or visual directions.

Do not repeat earlier chapters.

Do not invent historical facts or quotations.
"""

        result = self.llm.generate_structured(
            system_prompt=HISTORIAN_SYSTEM_PROMPT,
            user_prompt=prompt,
            response_model=ChapterScript,
        )

        return result.model_copy(
            update={"title": chapter.title}
        )

    def expand_chapter(
        self,
        topic: str,
        chapter: ChapterScript,
        target_words: int,
    ) -> ChapterScript:

        current_words = self.count_words(chapter)

        missing_words = (
            target_words - current_words
        )

        if missing_words <= 0:
            return chapter

        section_count = max(
            1,
            math.ceil(missing_words / 45),
        )

        existing_narration = (
            self.get_narration(chapter)
        )

        prompt = f"""
Documentary topic:
{topic}

Current chapter:
{chapter.title}

Existing narration:
{existing_narration}

The current chapter contains
{current_words} words.

We need approximately
{missing_words} additional words.

Generate ONLY new narration sections
that continue and deepen this chapter.

Generate approximately {section_count}
additional sections.

Add meaningful historical context,
explanations, causes or consequences.

IMPORTANT:

- Do not rewrite the existing narration.
- Do not repeat existing facts.
- Do not include a new introduction.
- Do not add filler.
- Do not invent historical evidence.
- Stay within the current chapter's subject.
- Maintain the existing narrative style.

The returned sections must contain only
the additional spoken narration.
"""

        expansion = self.llm.generate_structured(
            system_prompt=HISTORIAN_SYSTEM_PROMPT,
            user_prompt=prompt,
            response_model=ChapterScript,
        )

        existing_sections = {
            " ".join(
                section.narration.casefold().split()
            )
            for section in chapter.sections
        }

        new_sections = []

        for section in expansion.sections:

            normalized = " ".join(
                section.narration.casefold().split()
            )

            if normalized not in existing_sections:

                new_sections.append(section)

                existing_sections.add(normalized)

        return ChapterScript(
            title=chapter.title,
            sections=[
                *chapter.sections,
                *new_sections,
            ],
        )

    def shorten_chapter(
        self,
        topic: str,
        chapter: ChapterScript,
        target_words: int,
    ) -> ChapterScript:

        prompt = f"""
Documentary topic:
{topic}

Chapter:
{chapter.title}

Existing narration:
{self.get_narration(chapter)}

Rewrite this chapter to approximately
{target_words} words.

Preserve the important historical facts,
chronology and narrative continuity.

Remove repetition and unnecessary detail.

Use sections of approximately 35 to 60 words.

Do not introduce new factual claims.
"""

        result = self.llm.generate_structured(
            system_prompt=HISTORIAN_SYSTEM_PROMPT,
            user_prompt=prompt,
            response_model=ChapterScript,
        )

        return result.model_copy(
            update={"title": chapter.title}
        )

    def generate_chapter(
        self,
        topic: str,
        outline: DocumentaryOutline,
        chapter_index: int,
        target_words: int,
        previous_context: str = "",
    ) -> ChapterScript:

        minimum = int(target_words * 0.90)

        maximum = math.ceil(
            target_words * 1.15
        )

        chapter = self.generate_initial_chapter(
            topic=topic,
            outline=outline,
            chapter_index=chapter_index,
            target_words=target_words,
            previous_context=previous_context,
        )

        best_chapter = chapter

        best_distance = abs(
            self.count_words(chapter)
            - target_words
        )

        for attempt in range(
            self.MAX_EXPANSION_ATTEMPTS + 1
        ):

            word_count = self.count_words(chapter)

            print(
                f"Current chapter: {word_count} words "
                f"(target: {target_words})",
                flush=True,
            )

            if minimum <= word_count <= maximum:

                return chapter

            if attempt == self.MAX_EXPANSION_ATTEMPTS:
                break

            if word_count < minimum:

                print(
                    "Chapter too short. "
                    "Expanding existing narration...",
                    flush=True,
                )

                chapter = self.expand_chapter(
                    topic=topic,
                    chapter=chapter,
                    target_words=target_words,
                )

            else:

                print(
                    "Chapter too long. "
                    "Condensing narration...",
                    flush=True,
                )

                chapter = self.shorten_chapter(
                    topic=topic,
                    chapter=chapter,
                    target_words=target_words,
                )

            distance = abs(
                self.count_words(chapter)
                - target_words
            )

            if distance < best_distance:

                best_chapter = chapter
                best_distance = distance

        print(
            f"WARNING: Accepting closest chapter "
            f"with {self.count_words(best_chapter)} words. "
            "Final documentary length will be validated.",
            flush=True,
        )

        return best_chapter

    def save_checkpoint(
        self,
        outline: DocumentaryOutline,
        chapters: list[ChapterScript],
    ) -> None:

        if not self.checkpoint_dir:
            return

        checkpoint_path = (
            self.checkpoint_dir
            / "script_checkpoint.json"
        )

        data = {
            "outline": outline.model_dump(),
            "completed_chapters": [
                chapter.model_dump()
                for chapter in chapters
            ],
        }

        temporary_path = checkpoint_path.with_suffix(
            ".tmp"
        )

        temporary_path.write_text(
            json.dumps(
                data,
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        temporary_path.replace(checkpoint_path)

        print(
            f"Checkpoint saved: {checkpoint_path}",
            flush=True,
        )

    def generate(
        self,
        topic: str,
        duration_minutes: int,
    ) -> tuple[
        DocumentaryOutline,
        list[ChapterScript],
    ]:

        outline = self.generate_outline(
            topic=topic,
            duration_minutes=duration_minutes,
        )

        total_target = (
            duration_minutes
            * self.WORDS_PER_MINUTE
        )

        chapters = []

        previous_context = ""

        total_generated = 0

        for index, chapter in enumerate(
            outline.chapters
        ):

            remaining_chapters = (
                len(outline.chapters) - index
            )

            remaining_words = (
                total_target - total_generated
            )

            chapter_target = max(
                100,
                round(
                    remaining_words
                    / remaining_chapters
                ),
            )

            print(
                f"\nWriting chapter "
                f"{index + 1}/{len(outline.chapters)}: "
                f"{chapter.title}",
                flush=True,
            )

            script = self.generate_chapter(
                topic=topic,
                outline=outline,
                chapter_index=index,
                target_words=chapter_target,
                previous_context=previous_context,
            )

            chapters.append(script)

            words = self.count_words(script)

            total_generated += words

            previous_context = (
                script.sections[-1].narration
            )

            self.save_checkpoint(
                outline,
                chapters,
            )

            print(
                f"Chapter completed: {words} words",
                flush=True,
            )

            print(
                f"Progress: "
                f"{total_generated}/{total_target} words",
                flush=True,
            )

        minimum_total = (
            10 * self.WORDS_PER_MINUTE
        )

        maximum_total = (
            15 * self.WORDS_PER_MINUTE
        )

        estimated_duration = (
            total_generated
            / self.WORDS_PER_MINUTE
        )

        print("\nScript generation finished")

        print(f"Total words: {total_generated}")

        print(
            f"Estimated duration: "
            f"{estimated_duration:.2f} minutes"
        )

        if not minimum_total <= total_generated <= maximum_total:

            raise RuntimeError(
                "The completed script falls outside "
                "the estimated 10-15 minute duration. "
                "Review the saved checkpoint."
            )

        return outline, chapters
