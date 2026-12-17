from contextlib import nullcontext
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import settings
import topic_to_video
from topic_to_video import (
    AuthoredBeat,
    AuthoredChapter,
    OutlineChapter,
    TopicOutline,
    build_script,
    chapter_count,
    save_script,
)


@pytest.fixture(autouse=True)
def isolate_authoring_environment(monkeypatch):
    for name in ("GILDED_ECHO_FINANCE_PRODUCTION", "GILDED_ECHO_FINANCE_JOB", "GILDED_ECHO_FINANCE_STAGE",
                 "GILDED_ECHO_PRODUCTION_BUDGET_USD", "GILDED_ECHO_RUN_DIR", "GILDED_ECHO_ENCODE_LOG", "GILDED_ECHO_COMPLIANCE_CONTEXT"):
        monkeypatch.setenv(name, "")


def fake_client(word_count=140):
    outline = TopicOutline(
        title="A Test Documentary",
        summary="An educational overview of a fictional test topic and its context.",
        chapters=[
            OutlineChapter(
                title="Origins and context",
                summary="Introduce the topic and explain the historical context in a balanced way.",
            )
        ],
    )
    words = [f"word{index}" for index in range(word_count)]
    beats = []
    for start in range(0, word_count, 20):
        text = " ".join(words[start : start + 20])
        if len(text) < 30:
            text += " with enough context to finish this narration beat."
        beats.append(
            AuthoredBeat(
                text=text,
                visual_query="historical archive documentary",
                visual_description="Relevant archival objects and period setting.",
            )
        )
    chapter = AuthoredChapter(beats=beats)

    def generate_structured(*, response_model, **_kwargs):
        if response_model is TopicOutline:
            return outline
        if response_model is AuthoredChapter:
            return chapter
        if response_model is topic_to_video.ChapterAddition:
            return topic_to_video.ChapterAddition(focus="Synthetic repeated response",new_beats=chapter.beats)
        raise AssertionError(f"Unexpected schema: {response_model}")

    client = Mock()
    client.generate_structured.side_effect = generate_structured
    return client


def test_build_script_creates_maintained_video_script_without_fake_research():
    script = build_script(
        "A test topic",
        1,
        client=fake_client(),
        slug="test-topic",
    )

    assert script["slug"] == "test-topic"
    assert script["title"] == "A Test Documentary"
    assert len(script["chapters"]) == 1
    assert sum(len(beat["text"].split()) for beat in script["chapters"][0]["beats"]) == 140
    assert all(beat["visual"]["query"] for beat in script["chapters"][0]["beats"])
    assert script["research"] == []
    assert script["publish"] is False
    assert script["shorts"] == []
    assert "human fact-checking" in script["disclosure"]


def test_duration_distribution_is_bounded():
    assert chapter_count(1) == 1
    assert chapter_count(12) == 6
    assert chapter_count(60) == 8
    with pytest.raises(ValueError, match="Duration"):
        build_script("Topic", 0, client=fake_client())
    with pytest.raises(ValueError, match="Topic"):
        build_script("  ", 1, client=fake_client())


def test_rejects_outline_with_wrong_chapter_count():
    client = fake_client()
    client.generate_structured.side_effect = lambda **kwargs: TopicOutline(
        title="A Test Documentary",
        summary="An educational overview of a fictional test topic and its context.",
        chapters=[
            OutlineChapter(
                title="One chapter",
                summary="This is a sufficiently detailed chapter summary for testing.",
            ),
            OutlineChapter(
                title="Another chapter",
                summary="This is another sufficiently detailed summary for testing.",
            ),
        ],
    )
    with pytest.raises(RuntimeError, match="expected 1"):
        build_script("A test topic", 1, client=client)


def test_custom_music_is_selected_instead_of_generated_score(tmp_path, monkeypatch):
    monkeypatch.setattr(topic_to_video, "PROJECT_ROOT", tmp_path)
    music = tmp_path / "assets" / "music" / "theme.mp3"
    music.parent.mkdir(parents=True)
    music.write_bytes(b"fixture")

    script = build_script("A test topic", 1, client=fake_client(), music=music)

    assert script["music"] == ["assets/music/theme.mp3"]
    assert script["music_volume"] == 0.25
    assert "score" not in script


def test_repeated_short_replies_do_not_pad_the_generated_runtime():
    with pytest.raises(RuntimeError, match="repeated or too little new narration"):
        build_script("A test topic", 1, client=fake_client(word_count=60))


def test_save_script_writes_json_atomically(tmp_path: Path):
    output = save_script({"slug": "sample", "title": "Sample"}, tmp_path)

    assert output.read_text(encoding="utf-8").endswith('\n')
    assert not output.with_suffix(".json.part").exists()


def test_authoring_uses_same_finite_financial_production(monkeypatch, tmp_path):
    calls = []

    class Financial:
        @staticmethod
        def attach(root, slug):
            calls.append(("attach", root, slug))
            return "financial-fixture"

        @staticmethod
        def stage(root, name):
            calls.append(("stage", root, name))
            return nullcontext()

        @staticmethod
        def ledger():
            return "synthetic-ledger"

    import costs
    monkeypatch.setattr(costs, "runtime", Financial, raising=False)
    monkeypatch.setattr("compliance.registry.check_model", lambda model: calls.append(("model", model)))
    monkeypatch.setattr("costs.reports.write_report", lambda ledger, production: calls.append(("report", ledger, production)))
    monkeypatch.setattr(
        topic_to_video,
        "build_script",
        lambda *args, **kwargs: {"slug": kwargs["slug"]},
    )

    result = topic_to_video.author_with_budget(
        "Topic",
        1,
        model="local-test-model",
        music=None,
        budget_usd="2.50",
        production_root=tmp_path,
        slug="topic-slug",
    )

    assert result == {"slug": "topic-slug"}
    assert calls == [
        ("model", "local-test-model"),
        ("attach", tmp_path, "topic-slug"),
        ("stage", tmp_path, "authoring"),
        ("report", "synthetic-ledger", "financial-fixture"),
    ]


def test_cli_uses_saved_contact_and_launches_pipeline(monkeypatch, tmp_path):
    script = {"slug": "cli-topic", "title": "CLI topic", "chapters": []}
    monkeypatch.setattr(
        settings,
        "secret",
        lambda name: "contact@example.test" if name == "GILDED_ECHO_WIKIMEDIA_CONTACT" else "",
    )
    monkeypatch.setattr(
        settings,
        "load",
        lambda: type("Config", (), {"output_root": tmp_path})(),
    )
    monkeypatch.setattr(topic_to_video, "slugify", lambda _topic: "cli-topic")
    monkeypatch.setattr(topic_to_video, "author_with_budget", lambda *args, **kwargs: script)
    monkeypatch.setattr(topic_to_video, "save_script", lambda _script, _directory: tmp_path / "cli-topic.json")
    calls = []
    monkeypatch.setattr(topic_to_video, "run_production", lambda path, **kwargs: calls.append((path, kwargs)) or 0)

    assert topic_to_video.main(["--topic", "Test topic", "--duration", "1"]) == 0
    assert calls[0][1]["contact"] == "contact@example.test"


def authored(words, prefix):
    count = max(1, (words + 19) // 20)
    sizes = [words // count] * count
    sizes[-1] += words - sum(sizes)
    position = 0
    beats = []
    for size in sizes:
        beats.append(AuthoredBeat(text=" ".join(f"{prefix}word{n:04d}" for n in range(position, position + size)),
            visual_query="Original test illustration", visual_description="An original illustration for a synthetic test."))
        position += size
    return AuthoredChapter(beats=beats)


def queued_client(responses, count=1, *, allow_outline=True):
    client = Mock()
    replies = iter(responses)
    def generate(*, response_model, **kwargs):
        if response_model is TopicOutline:
            assert allow_outline, "Completed outline must not be generated again"
            return TopicOutline(title="A Test Documentary", summary="A synthetic documentary for authoring regression tests.",
                chapters=[OutlineChapter(title=f"Chapter {n}", summary="Explain this synthetic test chapter with new relevant context.") for n in range(count)])
        response = next(replies)
        if isinstance(response, Exception):raise response
        if response_model is topic_to_video.ChapterAddition and isinstance(response,AuthoredChapter):
            return topic_to_video.ChapterAddition(focus="Synthetic new editorial passage",new_beats=response.beats)
        return response
    client.generate_structured.side_effect = generate
    return client


def test_137_word_response_for_280_word_chapter_is_retained_and_completed():
    responses = [authored(280, "first"), authored(137, "partial"), authored(143, "continued")]
    responses += [authored(280, f"chapter{n}") for n in range(3, 7)]
    client = queued_client(responses, count=6)
    script = build_script("How Blockbuster Lost Everything to Netflix", 12, client=client, slug="regression")
    words = lambda chapter:sum(len(b['text'].split()) for b in chapter['beats'])
    assert words(script['chapters'][1]) == 280 and sum(map(words,script['chapters'])) == 1680
    assert script['chapters'][1]['beats'][0]['text'] == responses[1].beats[0].text
    assert client.generate_structured.call_count == 8


def test_sensible_partial_responses_can_finish_without_padding():
    client = queued_client([authored(60, "first"), authored(60, "second"), authored(20, "ending")])
    script = build_script("Test topic", 1, client=client)
    assert sum(len(b['text'].split()) for b in script['chapters'][0]['beats']) == 140


def test_near_target_response_does_not_trigger_a_tiny_extra_request():
    client = queued_client([authored(137, "complete")])
    script = build_script("Test topic", 1, client=client)
    assert sum(len(b['text'].split()) for b in script['chapters'][0]['beats']) == 137
    assert client.generate_structured.call_count == 2


def test_compatible_old_continuation_is_reused_without_new_generation():
    client = queued_client([authored(60, "first")])
    client.cached_structured.side_effect = lambda **kw:authored(80,"cached") if 'Write about 80 words' in kw['user_prompt'] else None
    script = build_script("Test topic", 1, client=client)
    assert sum(len(b['text'].split()) for b in script['chapters'][0]['beats']) == 140
    assert client.generate_structured.call_count == 2  # outline and initial chapter part
    assert client.cached_structured.call_count == 2  # missing initial cache, then cached continuation


def test_repeated_legacy_cache_reply_is_repaired_instead_of_replayed():
    first = authored(60, "first")
    client = queued_client([first, authored(80, "repair")])
    client.cached_structured.side_effect = lambda **kw:first if 'Write about 80 words' in kw['user_prompt'] else None
    script = build_script("Test topic", 1, client=client)
    assert sum(len(b['text'].split()) for b in script['chapters'][0]['beats']) == 140
    assert client.cached_structured.call_count == 2
    assert client.generate_structured.call_count == 3


def test_read_only_cache_lookup_never_starts_inference_on_a_miss(monkeypatch,tmp_path):
    from src.llm import LocalLLM
    monkeypatch.setattr(settings,'get',lambda:type('Config',(),{'ollama_host':'http://localhost:11434','cache_root':tmp_path})())
    monkeypatch.setattr('compliance.registry.check_model',lambda _:None)
    client = LocalLLM('synthetic-local-model')
    client.client = Mock()
    assert client.cached_structured('System','Not cached',AuthoredChapter) is None
    client.client.chat.assert_not_called()


def test_oversized_narration_still_fails_the_final_duration_guard(tmp_path):
    path = tmp_path / 'checkpoint.json'
    with pytest.raises(RuntimeError, match="Generated 400 words"):
        build_script("Test topic", 1, client=queued_client([authored(400,"long")]), checkpoint_path=path)
    assert json.loads(path.read_text())['chapters'][0]['beats']


def test_resume_preserves_finished_chapters_and_partial_beats(tmp_path):
    path = tmp_path / 'checkpoint.json'
    first = queued_client([authored(280, "complete"), authored(137, "partial"), RuntimeError("Synthetic interrupted request")], count=6)
    with pytest.raises(RuntimeError, match="Synthetic interrupted request"):
        build_script("Test topic", 12, client=first, slug='resume-test', checkpoint_path=path)
    state = json.loads(path.read_text())
    assert sum(len(b['text'].split()) for b in state['chapters'][1]['beats']) == 137
    continued = queued_client([authored(143, "recovered"), *[authored(280,f"new{n}") for n in range(3,7)]], count=6, allow_outline=False)
    script = build_script("Test topic", 12, client=continued, slug='resume-test', checkpoint_path=path)
    assert continued.generate_structured.call_count == 5
    assert script['chapters'][0]['beats'][0]['text'] == state['chapters'][0]['beats'][0]['text']
    assert json.loads(path.read_text())['status'] == 'authored'
    no_calls = Mock()
    assert build_script("Test topic", 12, client=no_calls, slug='resume-test', checkpoint_path=path) == script
    no_calls.generate_structured.assert_not_called()


def test_resume_cannot_reset_the_bounded_request_limit(tmp_path):
    path = tmp_path / 'checkpoint.json'
    with pytest.raises(RuntimeError, match="bounded requests"):
        build_script("Test topic", 1, client=fake_client(60), checkpoint_path=path)
    progress=json.loads(path.read_text())['chapters'][0]
    assert progress['parts']==2 and progress['recovery']['attempts']==2
    no_calls = Mock()
    with pytest.raises(RuntimeError, match="bounded requests"):
        build_script("Test topic", 1, client=no_calls, checkpoint_path=path)
    no_calls.generate_structured.assert_not_called()


def exhausted_checkpoint(path):
    build_script("Test topic",1,client=fake_client(),slug='same-production',checkpoint_path=path)
    state=json.loads(path.read_text());state['status']='authoring'
    state['chapters'][0]={'beats':[b.model_dump(mode='json') for b in authored(60,'existing').beats],
        'parts':4,'needs_repair':True}
    path.write_text(json.dumps(state))
    return state


def test_exhausted_legacy_checkpoint_gets_focused_recovery_without_resetting_parts(tmp_path):
    path=tmp_path/'checkpoint.json';before=exhausted_checkpoint(path)
    client=queued_client([authored(80,'additional')],allow_outline=False)
    script=build_script("Test topic",1,client=client,slug='same-production',checkpoint_path=path)
    progress=json.loads(path.read_text())['chapters'][0]
    assert progress['parts']==4 and progress['recovery']['attempts']==1
    assert progress['beats'][:3]==before['chapters'][0]['beats']
    assert sum(len(b['text'].split()) for b in script['chapters'][0]['beats'])==140
    request=client.generate_structured.call_args.kwargs
    assert request['response_model'] is topic_to_video.ChapterAddition
    assert before['chapters'][0]['beats'][0]['text'] not in request['user_prompt']


def test_second_recovery_can_add_new_analysis_after_first_repeats(tmp_path):
    path=tmp_path/'checkpoint.json';exhausted_checkpoint(path)
    client=queued_client([authored(60,'existing'),authored(80,'additional')],allow_outline=False)
    build_script("Test topic",1,client=client,slug='same-production',checkpoint_path=path)
    progress=json.loads(path.read_text())['chapters'][0]
    assert progress['parts']==4 and progress['recovery']['attempts']==2
    assert [r['new_words'] for r in progress['recovery']['outcomes']]==[0,80]


def test_failed_recovery_cannot_be_reset_by_resume(tmp_path):
    path=tmp_path/'checkpoint.json';exhausted_checkpoint(path)
    client=queued_client([authored(60,'existing'),authored(60,'existing')],allow_outline=False)
    with pytest.raises(RuntimeError,match='2 recovery requests'):
        build_script("Test topic",1,client=client,slug='same-production',checkpoint_path=path)
    untouched=path.read_bytes();no_calls=Mock()
    with pytest.raises(RuntimeError,match='2 recovery requests'):
        build_script("Test topic",1,client=no_calls,slug='same-production',checkpoint_path=path)
    assert path.read_bytes()==untouched
    no_calls.generate_structured.assert_not_called()


def test_recovery_respects_financial_retry_disable_before_inference(monkeypatch,tmp_path):
    from costs import runtime as financial
    from costs.ledger import FinancialStop
    path=tmp_path/'checkpoint.json';state=exhausted_checkpoint(path)
    policy=json.loads(Path('config/financial_policy.v1.json').read_text());policy['max_retries']=0
    policy_path=tmp_path/'policy.json';policy_path.write_text(json.dumps(policy))
    monkeypatch.setenv('GILDED_ECHO_FINANCIAL_POLICY',str(policy_path))
    monkeypatch.setenv('GILDED_ECHO_FINANCE_DB',str(tmp_path/'finance.sqlite3'))
    monkeypatch.setenv('GILDED_ECHO_PRODUCTION_BUDGET_USD','1.00')
    financial.attach(tmp_path,'same-production')
    client=Mock()
    with pytest.raises(FinancialStop,match='maximum retry count'):
        topic_to_video._repair_chapter(state,1,[140],TopicOutline.model_validate(state['outline']),
            client,topic_to_video._validate_saved_chapters(state,1),path)
    client.assert_not_called()


@pytest.mark.parametrize('change', [{'topic':'Different topic'},{'duration_minutes':2},{'model':'different-model'},{'slug':'different-production'}])
def test_changed_authoring_inputs_do_not_reuse_checkpoint(tmp_path, change):
    path = tmp_path / 'checkpoint.json'
    build_script("Test topic", 1, client=fake_client(), slug='original', checkpoint_path=path)
    before = path.read_bytes()
    options = dict(topic="Test topic", duration_minutes=1, model="qwen3:8b", slug='original', checkpoint_path=path, client=Mock())
    options.update(change)
    with pytest.raises(RuntimeError, match="Saved authoring inputs differ"):build_script(**options)
    assert path.read_bytes() == before
    options['client'].generate_structured.assert_not_called()


def test_invalid_checkpoint_is_preserved_without_model_call(tmp_path):
    path = tmp_path / 'checkpoint.json';path.write_text('damaged checkpoint')
    client = Mock()
    with pytest.raises(RuntimeError, match="checkpoint is invalid"):
        build_script("Test topic", 1, client=client, checkpoint_path=path)
    assert path.read_text() == 'damaged checkpoint'
    client.generate_structured.assert_not_called()


def test_cli_resume_keeps_existing_production_identity(monkeypatch, tmp_path):
    root = tmp_path / 'existing-production';root.mkdir()
    monkeypatch.setattr(settings,'secret',lambda _:"contact@example.test")
    monkeypatch.setattr(settings,'load',lambda:type('Config',(),{'output_root':tmp_path})())
    monkeypatch.setattr(topic_to_video,'slugify',lambda _:pytest.fail('Resume must not allocate another production'))
    calls = []
    monkeypatch.setattr(topic_to_video,'author_with_budget',lambda *a,**kw:calls.append(kw) or {'slug':kw['slug'],'chapters':[]})
    monkeypatch.setattr(topic_to_video,'run_production',lambda *a,**kw:0)
    assert topic_to_video.main(['--topic','Test topic','--duration','1','--resume','existing-production']) == 0
    assert calls[0]['slug'] == 'existing-production' and calls[0]['production_root'] == root


@pytest.mark.parametrize('slug',['../escape','missing-production'])
def test_invalid_resume_cannot_reach_authoring(monkeypatch,tmp_path,slug):
    monkeypatch.setattr(settings,'secret',lambda _:"contact@example.test")
    monkeypatch.setattr(settings,'load',lambda:type('Config',(),{'output_root':tmp_path})())
    monkeypatch.setattr(topic_to_video,'author_with_budget',lambda *a,**kw:pytest.fail('Invalid resume may not start inference'))
    with pytest.raises(SystemExit) as stopped:
        topic_to_video.main(['--topic','Test topic','--duration','1','--resume',slug])
    assert stopped.value.code == 2


@pytest.mark.parametrize('has_cost_report',[False,True])
def test_cli_authoring_failure_preserves_checkpoint_and_reports_only_existing_files(monkeypatch,tmp_path,capsys,has_cost_report):
    monkeypatch.setattr(settings,'secret',lambda _:"contact@example.test")
    monkeypatch.setattr(settings,'load',lambda:type('Config',(),{'output_root':tmp_path})())
    monkeypatch.setattr(topic_to_video,'slugify',lambda _:'failed-production')
    def failed(*args,**kwargs):
        root=kwargs['production_root'];(root/'.gilded_echo').mkdir()
        (root/'.gilded_echo/authoring_checkpoint.json').write_text('{"synthetic":true}')
        if has_cost_report:(root/'cost_report.json').write_text('{"synthetic":true}')
        raise topic_to_video.AuthoringError('Synthetic model under-production')
    monkeypatch.setattr(topic_to_video,'author_with_budget',failed)
    monkeypatch.setattr(topic_to_video,'run_production',lambda *a,**kw:pytest.fail('Failed authoring must not start video production'))
    with pytest.raises(SystemExit) as stopped:
        topic_to_video.main(['--topic','Test topic','--duration','1'])
    assert stopped.value.code==2
    error=capsys.readouterr().err
    assert 'Authoring checkpoint:' in error and '--resume failed-production' in error
    assert ('Cost report:' in error)==has_cost_report
    assert (tmp_path/'failed-production/.gilded_echo/authoring_checkpoint.json').is_file()


def test_resume_uses_same_real_budget_and_one_production_start(monkeypatch,tmp_path):
    import src.llm
    from costs import runtime as financial
    root = tmp_path / 'same-production';root.mkdir()
    monkeypatch.setenv('GILDED_ECHO_FINANCE_DB',str(tmp_path/'finance.sqlite3'))
    monkeypatch.setenv('GILDED_ECHO_FINANCIAL_POLICY',str(Path('config/financial_policy.v1.json').resolve()))
    monkeypatch.setenv('GILDED_ECHO_PRICING_REGISTRY',str(Path('config/pricing.v1.json').resolve()))
    monkeypatch.setattr('compliance.registry.check_model',lambda _:None)
    clients = iter([queued_client([authored(60,'saved'),RuntimeError('Synthetic interruption')]),
                    queued_client([authored(80,'restored')],allow_outline=False)])
    monkeypatch.setattr(src.llm,'LocalLLM',lambda **kw:next(clients))
    options = dict(model='synthetic-local-model',music=None,budget_usd='1.00',production_root=root,slug=root.name)
    with pytest.raises(RuntimeError,match='Synthetic interruption'):
        topic_to_video.author_with_budget('Test topic',1,**options)
    production_id = financial.attach(root,root.name)
    script = topic_to_video.author_with_budget('Test topic',1,**options)
    assert script['slug'] == root.name and (root/'cost_report.json').is_file()
    with financial.ledger().connect() as db:
        rows = db.execute("SELECT used_units FROM reservations WHERE production=? AND kind='stage'",(production_id,)).fetchall()
        assert len(rows) == 2
        assert sum(int(json.loads(row['used_units']).get('production_starts',0)) for row in rows) == 1
        assert db.execute('SELECT count(*) FROM productions').fetchone()[0] == 1
