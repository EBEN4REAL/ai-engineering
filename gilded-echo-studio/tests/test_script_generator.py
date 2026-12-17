
from unittest.mock import Mock

from src.script_generator import ScriptGenerator

from src.generation_models import (
    ChapterScript,
    NarrationSection,
    ChapterOutline,
    DocumentaryOutline,
)


def make_chapter(words: int) -> ChapterScript:

    narration = " ".join(
        f"word{i}" for i in range(words)
    )

    return ChapterScript(
        title="Test chapter",
        sections=[
            NarrationSection(
                narration=narration
            )
        ],
    )


def make_outline():

    return DocumentaryOutline(
        title="Test documentary",
        chapters=[
            ChapterOutline(
                title=f"Chapter {i}",
                summary="Historical context",
            )
            for i in range(1, 7)
        ],
    )


def test_count_words():

    generator = ScriptGenerator(
        llm=Mock()
    )

    chapter = make_chapter(280)

    assert generator.count_words(chapter) == 280


def test_accept_valid_chapter():

    generator = ScriptGenerator(
        llm=Mock()
    )

    generator.generate_initial_chapter = Mock(
        return_value=make_chapter(280)
    )

    generator.expand_chapter = Mock()

    result = generator.generate_chapter(
        topic="Ancient Rome",
        outline=make_outline(),
        chapter_index=0,
        target_words=280,
    )

    assert generator.count_words(result) == 280

    generator.expand_chapter.assert_not_called()


def test_expand_short_chapter():

    generator = ScriptGenerator(
        llm=Mock()
    )

    generator.generate_initial_chapter = Mock(
        return_value=make_chapter(217)
    )

    generator.expand_chapter = Mock(
        return_value=make_chapter(280)
    )

    result = generator.generate_chapter(
        topic="Ancient Rome",
        outline=make_outline(),
        chapter_index=0,
        target_words=280,
    )

    assert generator.count_words(result) == 280

    generator.expand_chapter.assert_called_once()


def test_fallback_when_expansion_fails():

    generator = ScriptGenerator(
        llm=Mock()
    )

    generator.generate_initial_chapter = Mock(
        return_value=make_chapter(217)
    )

    generator.expand_chapter = Mock(
        return_value=make_chapter(230)
    )

    result = generator.generate_chapter(
        topic="Ancient Rome",
        outline=make_outline(),
        chapter_index=0,
        target_words=280,
    )

    assert generator.count_words(result) == 230


def test_shorten_long_chapter():

    generator = ScriptGenerator(
        llm=Mock()
    )

    generator.generate_initial_chapter = Mock(
        return_value=make_chapter(400)
    )

    generator.shorten_chapter = Mock(
        return_value=make_chapter(280)
    )

    result = generator.generate_chapter(
        topic="Ancient Rome",
        outline=make_outline(),
        chapter_index=0,
        target_words=280,
    )

    assert generator.count_words(result) == 280

    generator.shorten_chapter.assert_called_once()
