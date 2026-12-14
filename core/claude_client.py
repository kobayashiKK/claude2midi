"""
Claude API wrapper: natural-language brief → PhraseDocument.

Runs synchronously (the UI calls it from a QThread worker) and reports
progress through a callback.  The anthropic client is injectable so tests
can run without network access.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

import anthropic

from .phrase_model import PhraseDocument
from .phrase_parser import parse_phrase, Issue, PhraseParseError
from .phrase_ops import merge_bars
from .prompt_builder import (SYSTEM_PROMPT, GenerationRequest, RefineRequest,
                             build_generation_messages, build_refine_messages)
from .schema import PHRASE_SCHEMA

DEFAULT_MODEL = "claude-opus-5-5"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "medium"
MAX_TOKENS = 64000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_NOTE_KEY = '"pitch"'   # one per note in the streamed JSON


class ClaudeError(Exception):
    """User-facing failure (message is Japanese, shown as-is in the UI)."""


class GenerationCancelled(ClaudeError):
    pass


class GenerationRefused(ClaudeError):
    def __init__(self, message: str, category: str | None = None):
        super().__init__(message)
        self.category = category


@dataclass
class Progress:
    phase: str               # "waiting" | "thinking" | "writing"
    notes_written: int = 0


@dataclass
class GenerationResult:
    doc: PhraseDocument
    issues: list[Issue] = field(default_factory=list)
    raw_json: str = ""
    model: str = ""                  # model that actually served the request
    fallback_used: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


ProgressCallback = Callable[[Progress], None]


class ClaudeClient:
    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL,
                 effort: str = DEFAULT_EFFORT, client: anthropic.Anthropic | None = None):
        if effort not in EFFORT_LEVELS:
            raise ValueError(f"unknown effort: {effort}")
        # api_key=None → SDK default resolution (ANTHROPIC_API_KEY or `ant auth login` profile)
        self._client = client if client is not None else (
            anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic())
        self.model = model
        self.effort = effort

    # ── public API ─────────────────────────────────────────────────────

    def generate(self, req: GenerationRequest, on_progress: ProgressCallback | None = None,
                 cancel: threading.Event | None = None) -> GenerationResult:
        return self._run(build_generation_messages(req), req.meta, on_progress, cancel)

    def refine(self, req: RefineRequest, on_progress: ProgressCallback | None = None,
               cancel: threading.Event | None = None) -> GenerationResult:
        result = self._run(build_refine_messages(req), req.previous.meta, on_progress, cancel)
        if req.first_bar is not None:
            result.doc = merge_bars(req.previous, result.doc, req.first_bar, req.last_bar or req.first_bar)
        return result

    def generate_variations(self, req: GenerationRequest, count: int = 3,
                            on_progress: Callable[[int, Progress], None] | None = None,
                            cancel: threading.Event | None = None
                            ) -> list[GenerationResult | ClaudeError]:
        """Run ``count`` variations in parallel. Failures are returned in place."""
        def one(i: int):
            sub = GenerationRequest(req.description, req.meta, variation=i, context=req.context)
            cb = (lambda p, i=i: on_progress(i, p)) if on_progress else None
            try:
                return self.generate(sub, cb, cancel)
            except ClaudeError as e:
                return e

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(one, range(count)))

    # ── internals ──────────────────────────────────────────────────────

    def _run(self, messages, expected_meta, on_progress, cancel) -> GenerationResult:
        def report(p: Progress):
            if on_progress:
                on_progress(p)

        report(Progress("waiting"))
        text_parts: list[str] = []
        notes = 0
        tail = ""
        try:
            with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=messages,
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": PHRASE_SCHEMA},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                for event in stream:
                    if cancel is not None and cancel.is_set():
                        raise GenerationCancelled("生成をキャンセルしました")
                    if event.type == "content_block_start":
                        if event.content_block.type == "thinking":
                            report(Progress("thinking", notes))
                    elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                        chunk = event.delta.text
                        text_parts.append(chunk)
                        # Count on tail+chunk so a key split across two deltas is still seen.
                        window = tail + chunk
                        new = window.count(_NOTE_KEY) - tail.count(_NOTE_KEY)
                        tail = window[-(len(_NOTE_KEY) - 1):]
                        if new:
                            notes += new
                            report(Progress("writing", notes))
                final = stream.get_final_message()
        except GenerationCancelled:
            raise
        except anthropic.AuthenticationError as e:
            raise ClaudeError("APIキーが無効です。設定画面でキーを確認してください。") from e
        except anthropic.PermissionDeniedError as e:
            raise ClaudeError("このAPIキーではモデルを利用できません。") from e
        except anthropic.RateLimitError as e:
            raise ClaudeError("APIの利用上限に達しました。しばらく待ってから再実行してください。") from e
        except anthropic.BadRequestError as e:
            raise ClaudeError(f"リクエストが拒否されました: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise ClaudeError(f"APIエラー ({e.status_code}): {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ClaudeError("Claude APIに接続できません。ネットワークを確認してください。") from e

        if final.stop_reason == "refusal":
            details = getattr(final, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise GenerationRefused("Claudeがこのリクエストへの回答を見送りました。表現を変えて再実行してください。", category)
        if final.stop_reason == "max_tokens":
            raise ClaudeError("出力が長すぎて途中で切れました。小節数を減らすか、細かいグリッドをやめて再実行してください。")

        raw = "".join(b.text for b in final.content if getattr(b, "type", None) == "text") or "".join(text_parts)
        try:
            doc, issues = parse_phrase(raw, expected=expected_meta)
        except PhraseParseError as e:
            raise ClaudeError(f"Claudeの出力を解釈できませんでした: {e}") from e

        usage = getattr(final, "usage", None)
        iterations = getattr(usage, "iterations", None) or []
        return GenerationResult(
            doc=doc,
            issues=issues,
            raw_json=raw,
            model=getattr(final, "model", self.model),
            fallback_used=any(getattr(it, "type", None) == "fallback_message" for it in iterations),
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
        )
