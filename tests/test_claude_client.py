"""ClaudeClient tests with a fake anthropic client (no network)."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from core.claude_client import (ClaudeClient, ClaudeError, GenerationCancelled, GenerationRefused,
                                FALLBACK_BETA, DEFAULT_MODEL)
from core.phrase_model import PhraseMeta
from core.phrase_parser import parse_phrase
from core.prompt_builder import (GenerationRequest, RefineRequest, SYSTEM_PROMPT,
                                 build_generation_messages, build_refine_messages)
from core.schema import PHRASE_SCHEMA

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())
META = PhraseMeta(bpm=140, key="D minor", bars=4)


class FakeStream:
    def __init__(self, text: str, stop_reason="end_turn", model=DEFAULT_MODEL, iterations=None,
                 stop_details=None, chunk=200):
        self._text, self._chunk = text, chunk
        self._final = NS(
            stop_reason=stop_reason, stop_details=stop_details, model=model,
            content=[NS(type="thinking", thinking=""), NS(type="text", text=text)],
            usage=NS(input_tokens=1000, output_tokens=5000, iterations=iterations),
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        yield NS(type="content_block_start", content_block=NS(type="thinking"))
        yield NS(type="content_block_start", content_block=NS(type="text"))
        for i in range(0, len(self._text), self._chunk):
            yield NS(type="content_block_delta", delta=NS(type="text_delta", text=self._text[i:i + self._chunk]))

    def get_final_message(self):
        return self._final


class FakeAnthropic:
    def __init__(self, *streams):
        self.calls: list[dict] = []
        self._streams = list(streams)
        self._lock = threading.Lock()
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kwargs):
        with self._lock:
            self.calls.append(kwargs)
            return self._streams.pop(0) if len(self._streams) > 1 else self._streams[0]


def make_client(*streams, effort="medium"):
    fake = FakeAnthropic(*streams)
    return ClaudeClient(client=fake, effort=effort), fake


def test_generate_request_shape_and_result():
    client, fake = make_client(FakeStream(json.dumps(FIXTURE)))
    progress = []
    res = client.generate(GenerationRequest("冷たいアルペジオ", META), on_progress=progress.append)

    kw = fake.calls[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["system"] == SYSTEM_PROMPT
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert kw["output_config"]["effort"] == "medium"
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": PHRASE_SCHEMA}
    assert "thinking" not in kw          # Opus 5.5: adaptive thinking is implicit
    assert "冷たいアルペジオ" in kw["messages"][0]["content"]

    assert len(res.doc.notes) == 72 and res.issues == []
    assert res.output_tokens == 5000 and not res.fallback_used
    phases = [p.phase for p in progress]
    assert phases[0] == "waiting" and "thinking" in phases
    assert progress[-1].phase == "writing" and progress[-1].notes_written == 72


def test_user_frame_overrides_echo():
    data = dict(FIXTURE, meta=dict(FIXTURE["meta"], bpm=90))
    client, _ = make_client(FakeStream(json.dumps(data)))
    res = client.generate(GenerationRequest("x", META))
    assert res.doc.meta.bpm == 140
    assert any("BPM" in i.message for i in res.issues)


def test_fallback_detected():
    stream = FakeStream(json.dumps(FIXTURE), model="claude-opus-4-8",
                        iterations=[NS(type="message"), NS(type="fallback_message")])
    client, _ = make_client(stream)
    res = client.generate(GenerationRequest("x", META))
    assert res.fallback_used and res.model == "claude-opus-4-8"


def test_refusal_and_truncation_raise():
    client, _ = make_client(FakeStream("", stop_reason="refusal", stop_details=NS(category="cyber")))
    with pytest.raises(GenerationRefused) as ei:
        client.generate(GenerationRequest("x", META))
    assert ei.value.category == "cyber"

    client, _ = make_client(FakeStream('{"plan": "…', stop_reason="max_tokens"))
    with pytest.raises(ClaudeError, match="長すぎ"):
        client.generate(GenerationRequest("x", META))


def test_unparseable_output_raises():
    client, _ = make_client(FakeStream("not json"))
    with pytest.raises(ClaudeError, match="解釈"):
        client.generate(GenerationRequest("x", META))


def test_cancel():
    client, _ = make_client(FakeStream(json.dumps(FIXTURE)))
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(GenerationCancelled):
        client.generate(GenerationRequest("x", META), cancel=cancel)


def test_variations_run_in_parallel_with_distinct_hints():
    client, fake = make_client(FakeStream(json.dumps(FIXTURE)))
    results = client.generate_variations(GenerationRequest("x", META), count=3)
    assert len(results) == 3 and all(not isinstance(r, Exception) for r in results)
    contents = sorted(c["messages"][0]["content"] for c in fake.calls)
    assert len(set(contents)) == 3
    assert sum("variation 3" in c for c in contents) == 1


def test_variations_keep_failures_in_place():
    good = FakeStream(json.dumps(FIXTURE))
    bad = FakeStream("", stop_reason="refusal")
    client, _ = make_client(bad, good)
    results = client.generate_variations(GenerationRequest("x", META), count=2)
    assert sum(isinstance(r, ClaudeError) for r in results) == 1


def test_refine_restores_bars_outside_range():
    previous, _ = parse_phrase(FIXTURE)
    revised = json.loads(json.dumps(FIXTURE))
    for n in revised["notes"]:
        n["vel"] = 30        # Claude changed every bar...
    client, fake = make_client(FakeStream(json.dumps(revised)))
    res = client.refine(RefineRequest(previous, "3小節目を弱く", first_bar=3, last_bar=3))
    # ...but only bar 3 is taken from the revision
    assert {n.velocity for n in res.doc.notes if n.bar == 3} == {30}
    assert 30 not in {n.velocity for n in res.doc.notes if n.bar != 3}
    msg = fake.calls[0]["messages"][0]["content"]
    assert "Change ONLY bars 3–3" in msg and '"pitch": "D4"' in msg


def test_generation_message_contents():
    msg = build_generation_messages(GenerationRequest("brief", PhraseMeta(time_sig_num=6, time_sig_den=8,
                                                                          steps_per_beat=6), context="bass: D1"))
    text = msg[0]["content"]
    assert "6/8" in text and "16th-note triplets" in text and "18 steps per bar" in text
    assert "bass: D1" in text
    refine = build_refine_messages(RefineRequest(parse_phrase(FIXTURE)[0], "全体を明るく"))
    assert "You may change any bar" in refine[0]["content"]


def test_invalid_effort_rejected():
    with pytest.raises(ValueError):
        ClaudeClient(client=FakeAnthropic(FakeStream("{}")), effort="huge")


def test_note_count_survives_split_chunks():
    client, _ = make_client(FakeStream(json.dumps(FIXTURE), chunk=3))
    progress = []
    client.generate(GenerationRequest("x", META), on_progress=progress.append)
    assert progress[-1].notes_written == 72
