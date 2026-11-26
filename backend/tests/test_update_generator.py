import json

import httpx

from app.core.config import get_settings
from app.services.update_generator import UpdateGenerator, format_deterministic, polish_sentence, split_items

EXAMPLE = dict(
    yesterday="- Debugged subgraph failure.\n- investigated authentication issue\n- Checked UAT services",
    today="* Merge Dependabot PRs\n* resolve merge conflicts\n* Redeploy changes",
    blockers="- None.",
)


def test_deterministic_example_from_spec():
    out = format_deterministic(EXAMPLE["yesterday"], EXAMPLE["today"], EXAMPLE["blockers"])
    assert out == (
        "Yesterday:\n- Debugged subgraph failure.\n- Investigated authentication issue.\n- Checked UAT services.\n\n"
        "Today:\n- Merge Dependabot PRs.\n- Resolve merge conflicts.\n- Redeploy changes.\n\n"
        "Blockers:\n- None."
    )


def test_does_not_invent_or_drop_items():
    out = format_deterministic("a\nb\nc", "d", "")
    assert out.count("\n- ") + (1 if out.startswith("- ") else 0) == 5  # 3 + 1 + "None."
    assert "None." in out


def test_preserves_technical_terms():
    assert polish_sentence("kubectl rollout restart for auth-svc") == "kubectl rollout restart for auth-svc."
    assert polish_sentence("npm audit fix on UI") == "npm audit fix on UI."
    assert polish_sentence("fixed GraphQL N+1 in getUser , retried") == "Fixed GraphQL N+1 in getUser, retried."
    assert polish_sentence("iOS build") == "iOS build."


def test_bullets_and_numbering_are_stripped():
    assert split_items("1. one\n2) two\n• three\n\n  - four  ") == ["one", "two", "three", "four"]


def test_blockers_variants():
    for none in ("none", "NA", "nil", "", "No blockers", "-"):
        assert format_deterministic("x", "y", none).endswith("Blockers:\n- None.")
    assert format_deterministic("x", "y", "waiting on VPN access").endswith("- Waiting on VPN access.")


def test_ai_used_only_when_active_and_falls_back_on_error():
    cfg = get_settings().model_copy(update={"ai_enabled": True, "ai_provider": "openai", "ai_model": "m"})

    def ok(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "Do NOT add, invent" in body["messages"][0]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "Yesterday:\n- A.\n\nToday:\n- B.\n\nBlockers:\n- None."}}]})

    gen = UpdateGenerator(cfg, ai_active=True, client=httpx.Client(transport=httpx.MockTransport(ok)))
    res = gen.generate("a", "b", "")
    assert res.method == "ai:openai" and res.content.startswith("Yesterday:")

    def boom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    gen = UpdateGenerator(cfg, ai_active=True, client=httpx.Client(transport=httpx.MockTransport(boom)))
    res = gen.generate("a", "b", "")
    assert res.method == "deterministic" and res.warnings

    # Not active (no consent) -> no network call at all
    def fail(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not be called")

    gen = UpdateGenerator(cfg, ai_active=False, client=httpx.Client(transport=httpx.MockTransport(fail)))
    assert gen.generate("a", "b", "").method == "deterministic"


def test_ai_output_missing_sections_is_rejected():
    cfg = get_settings().model_copy(update={"ai_enabled": True, "ai_provider": "openai", "ai_model": "m"})
    bad = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "I did lots of great work!"}}]}))
    res = UpdateGenerator(cfg, ai_active=True, client=httpx.Client(transport=bad)).generate("a", "b", "")
    assert res.method == "deterministic"
