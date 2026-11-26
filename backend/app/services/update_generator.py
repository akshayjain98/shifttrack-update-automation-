"""Turns rough notes into a clean daily update.

* Deterministic formatter (default, AI_ENABLED=false): normalises bullets, capitalisation and
  punctuation only. It never adds, removes or rewords facts.
* Optional LLM (AI_ENABLED=true *and* consent granted in the dashboard): improves grammar under a
  strict "do not invent" prompt. Any failure falls back to the deterministic formatter.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx

from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)

_BULLET = re.compile(r"^\s*(?:[-*•●▪◦‣>]+|\d+[.)]|[a-zA-Z][.)](?=\s))\s*")
_NONE_WORDS = {"none", "nil", "na", "n/a", "no", "no blockers", "nothing", "-", "no blocker", "none so far"}
# Lower-case technical words that must stay lower-case even at the start of a sentence.
_KEEP_LOWER_START = re.compile(r"^(?:[a-z]+[A-Z][\w]*|[a-z]+[._/][\w./-]*|npm|pnpm|git|kubectl|iOS|macOS|eBPF)\b")


@dataclass
class GeneratedUpdate:
    content: str
    method: str  # "deterministic" | "ai:<provider>"
    warnings: list[str]


def split_items(text: str) -> list[str]:
    """Split rough notes into items: one per non-empty line, with bullet markers removed."""
    items: list[str] = []
    for raw in (text or "").replace("\r", "").split("\n"):
        line = _BULLET.sub("", raw).strip()
        if line:
            items.append(line)
    return items


def polish_sentence(item: str) -> str:
    s = " ".join(item.split())
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)             # no space before punctuation
    s = re.sub(r"([,;:])(?=[^\s\d/])", r"\1 ", s)      # space after punctuation (not in 10:30, a/b)
    s = re.sub(r"\bi\b", "I", s)                        # standalone "i"
    s = re.sub(r"\.{2,}$", ".", s)
    if s and not _KEEP_LOWER_START.match(s) and s[0].islower():
        s = s[0].upper() + s[1:]
    if s and s[-1] not in ".!?":
        s += "."
    return s


def is_none(text: str) -> bool:
    items = split_items(text)
    return not items or (len(items) == 1 and items[0].strip(" .").lower() in _NONE_WORDS)


def format_deterministic(yesterday: str, today: str, blockers: str) -> str:
    def section(title: str, text: str, empty: str) -> str:
        items = [polish_sentence(i) for i in split_items(text)]
        body = "\n".join(f"- {i}" for i in items) if items else f"- {empty}"
        return f"{title}:\n{body}"

    blockers_text = "- None." if is_none(blockers) else "\n".join(
        f"- {polish_sentence(i)}" for i in split_items(blockers)
    )
    return "\n\n".join(
        [
            section("Yesterday", yesterday, "No updates."),
            section("Today", today, "No updates."),
            f"Blockers:\n{blockers_text}",
        ]
    )


SYSTEM_PROMPT = """You rewrite an engineer's rough daily work notes into a professional daily update in simple English.
Rules:
- Fix grammar and spelling. Keep sentences short and concise.
- Preserve every technical term, name, ticket ID, service name and acronym exactly as written.
- Do NOT add, invent, infer or embellish any work, outcome, metric or progress. Do not claim something is completed unless the notes say so.
- Do NOT drop any item from the notes.
- Output exactly three sections in this order, as plain text with "- " bullets:
Yesterday:
- ...

Today:
- ...

Blockers:
- ...
- If there are no blockers write "- None."
- Output only the update, no preamble or commentary."""


class UpdateGenerator:
    def __init__(self, settings: Settings | None = None, *, ai_active: bool = False, client: httpx.Client | None = None):
        self.cfg = settings or get_settings()
        self.ai_active = ai_active
        self._client = client

    def generate(self, yesterday: str, today: str, blockers: str) -> GeneratedUpdate:
        warnings: list[str] = []
        if not split_items(yesterday) and not split_items(today):
            warnings.append("Both 'Yesterday' and 'Today' are empty.")
        if self.ai_active:
            try:
                content = self._generate_ai(yesterday, today, blockers)
                missing = self._sanity_check(content)
                if missing:
                    raise ValueError(f"AI output missing sections: {', '.join(missing)}")
                return GeneratedUpdate(content, f"ai:{self.cfg.ai_provider}", warnings)
            except Exception as exc:  # network, provider, validation
                log.warning("AI generation failed, using deterministic formatter: %s", type(exc).__name__)
                warnings.append(f"AI generation failed ({type(exc).__name__}); used the deterministic formatter.")
        return GeneratedUpdate(format_deterministic(yesterday, today, blockers), "deterministic", warnings)

    # ------------------------------------------------------------------ AI
    @staticmethod
    def _sanity_check(content: str) -> list[str]:
        return [s for s in ("Yesterday:", "Today:", "Blockers:") if s not in content]

    def _user_prompt(self, yesterday: str, today: str, blockers: str) -> str:
        return f"Yesterday notes:\n{yesterday.strip() or '(none)'}\n\nToday notes:\n{today.strip() or '(none)'}\n\nBlockers notes:\n{blockers.strip() or 'None'}"

    def _http(self) -> httpx.Client:
        return self._client or httpx.Client(timeout=60)

    def _generate_ai(self, yesterday: str, today: str, blockers: str) -> str:
        prompt = self._user_prompt(yesterday, today, blockers)
        key = self.cfg.ai_api_key.get_secret_value()
        client = self._http()
        if self.cfg.ai_provider == "anthropic":
            base = (self.cfg.ai_base_url or "https://api.anthropic.com").rstrip("/")
            r = client.post(
                f"{base}/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={
                    "model": self.cfg.ai_model,
                    "max_tokens": 1024,
                    "system": SYSTEM_PROMPT,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            r.raise_for_status()
            data = r.json()
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        elif self.cfg.ai_provider == "openai":
            base = (self.cfg.ai_base_url or "https://api.openai.com/v1").rstrip("/")
            headers = {"content-type": "application/json"}
            if key:
                headers["authorization"] = f"Bearer {key}"
            r = client.post(
                f"{base}/chat/completions",
                headers=headers,
                json={
                    "model": self.cfg.ai_model,
                    "temperature": 0.2,
                    "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
                },
            )
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
        else:  # pragma: no cover - guarded by config validation
            raise ValueError("Unsupported AI provider")
        return text.strip()
