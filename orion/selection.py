"""Fail-closed coding-provider choices, independent of the conversational model's guesses."""
from __future__ import annotations

import re
from dataclasses import dataclass


class ChoiceRequired(ValueError):
    pass


@dataclass(frozen=True)
class Choice:
    engineer: str
    model: str = ""


def is_choice_reply(text: str) -> bool:
    text = re.sub(r"^(?:(?:okay|ok|yes|yeah|sure)[, .!]*\s*)+", "", text.strip(), flags=re.I)
    text = re.sub(r"^(?:just\s+)?do\s+", "", text, flags=re.I)
    return bool(re.match(r"^(?:(?:please )?(?:use|choose|go with|switch to)\s+)?"
                         r"(?:claude|codex|chat\s?gpt|local|ollama|opus|sonnet|haiku|fable|gpt-|auto\b|you choose\b)",
                         text.strip(), re.I))


def explicit(text: str) -> Choice | None:
    value = text.lower().strip()
    # A forbidden provider is not a positive selection.
    value = re.sub(r"\b(?:do not|don't|not|never|rather than|instead of)\s+(?:use\s+)?"
                   r"(?:claude(?: code)?|codex|chatgpt|local(?: model)?)\b", "", value)
    # A provider named as a comparison is a design reference, not a choice. On 24 Nov 2026 "make it like the
    # ChatGPT Astra galaxy thing" sent a mind-map job to Codex twice.
    value = re.sub(r"\b(?:like|as in|similar to|inspired by|style of|resembl\w+|cop(?:y|ying|ies)|look(?:s|ing)? like)\s+"
                   r"(?:the\s+|a\s+|an\s+|that\s+)?(?:claude(?: code)?|codex|chat\s?gpt|openai|anthropic)\b"
                   r"(?:\s+[a-z0-9-]+){0,3}?(?=\s+(?:thing|style|look|design|galaxy|app|ui|interface|one)\b|[.,;!?]|$)",
                   "", value)
    providers, models = set(), set()
    for pattern, provider in ((r"\b(?:claude|cloud code|anthropic)\b", "claude"),
                              (r"\b(?:codex|codecs|chat\s?gpt|openai)\b", "codex"),
                              (r"\b(?:local (?:coding )?model|local coder|ollama|opencode)\b", "local")):
        if re.search(pattern, value):
            providers.add(provider)
    if value == "local" or re.search(r"\b(?:use|using|choose|with|switch to)\s+(?:the\s+)?local\b(?!\s+development\b)", value):
        providers.add("local")
    for model in re.findall(r"\b(?:gpt-[a-z0-9][a-z0-9._-]*|claude-(?!code\b)[a-z0-9][a-z0-9._-]*|"
                            r"(?:gemma|qwen|llama)[a-z0-9._-]*(?::[a-z0-9._-]+)?)\b", value):
        models.add(model)
        providers.add("codex" if model.startswith("gpt-") else "claude" if model.startswith("claude-") else "local")
    if re.search(r"\b(?:opus|sonnet|haiku|fable)\s+\d", value):
        raise ChoiceRequired("Please give the exact Claude model ID for that version, or say just its model alias.")
    for short in re.findall(r"(?<![-\w])(opus|sonnet|haiku|fable)(?![-\w])", value):
        providers.add("claude")
        models.add("claude-fable-5-2" if short == "fable" else short)
    auto = bool(re.search(r"\b(?:choose automatically|automatic fallback|use auto|any provider|any engineer)\b", value)
                or value in ("auto", "automatic", "you choose"))
    if auto and not providers:
        return Choice("auto")
    if len(providers) > 1 or len(models) > 1:
        raise ChoiceRequired("Which single provider and model should I use: Claude, Codex, or local? I won't guess.")
    if providers:
        default = "default" if re.search(r"\bdefault(?: model)?\b", value) else ""
        return Choice(next(iter(providers)), next(iter(models), default))
    return None


def validate(engineer: str, model: str = "") -> Choice:
    aliases = {"claude code": "claude", "cloud code": "claude", "chatgpt": "codex", "chat gpt": "codex",
               "openai": "codex", "ollama": "local", "local model": "local"}
    key = aliases.get(engineer.lower().strip(), engineer.lower().strip())
    if key not in ("claude", "codex", "local", "auto"):
        raise ChoiceRequired("Choose Claude, Codex, or local before coding. Say auto only if you want provider fallback.")
    model = model.strip()
    if model.lower() == "default":
        model = ""
    if model and (key == "auto" or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]*", model)):
        raise ChoiceRequired("Please give one provider and an exact model name; a model cannot be bound to auto.")
    inferred = explicit(model) if model else None
    if inferred and inferred.engineer != key:
        raise ChoiceRequired(f"Model {model} does not belong to {key}. Which provider/model did you intend?")
    return Choice(key, inferred.model if inferred and inferred.model else model)
