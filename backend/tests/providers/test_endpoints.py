"""The endpoint registry: every provider shows the faces Sanctuary can use, not just chat and models."""

from types import SimpleNamespace

import httpx

from app.providers import endpoints


def provider(base_url: str, **extra):
    return SimpleNamespace(base_url=base_url, endpoints=extra.get("endpoints", []), endpoint_checks=extra.get("endpoint_checks", {}))


def by_id(base_url: str):
    return {e.id: e for e in endpoints.for_provider(provider(base_url))}


def test_deepseek_keeps_its_balance_and_docs():
    found = by_id("https://api.deepseek.com")
    assert found["chat"].url == "https://api.deepseek.com/chat/completions"
    assert found["balance"].url == "https://api.deepseek.com/user/balance"
    assert found["status"].url == "https://status.deepseek.com/"
    assert found["chat"].checkable is False  # a chat probe would cost money


def test_zai_lists_both_openai_and_anthropic_faces_and_its_plan_pages():
    found = by_id("https://api.z.ai/api/coding/paas/v4")
    assert found["chat"].url == "https://api.z.ai/api/coding/paas/v4/chat/completions"
    assert found["models"].url == "https://api.z.ai/api/coding/paas/v4/models"
    assert found["anthropic"].url == "https://api.z.ai/api/anthropic"
    assert found["quota"].url == "https://api.z.ai/api/monitor/usage/quota/limit"
    assert found["pricing"].url == "https://docs.z.ai/guides/overview/pricing"
    assert found["plan"].url == "https://docs.z.ai/devpack/overview"
    # The pay-as-you-go preset keeps the same faces, only the OpenAI base changes.
    assert by_id("https://api.z.ai/api/paas/v4")["chat"].url == "https://api.z.ai/api/paas/v4/chat/completions"
    assert endpoints.balance_url(provider("https://api.z.ai/api/coding/paas/v4")) is None


def test_opencode_lists_every_face_of_the_gateway():
    found = by_id("https://opencode.ai/inference/go/openai/v1")
    assert found["chat"].url == "https://opencode.ai/inference/go/openai/v1/chat/completions"
    assert found["models"].url == "https://opencode.ai/inference/go/v1/models"
    assert found["anthropic"].url == "https://opencode.ai/inference/go/anthropic/v1/messages"
    assert found["responses"].url == "https://opencode.ai/inference/go/openai/v1/responses"
    assert found["status"].url == "https://status.opencode.ai/"
    assert found["chat"].checkable is False


def test_a_provider_with_no_known_list_gets_derived_faces():
    found = by_id("https://api.example.com/v1")
    assert found["chat"].url == "https://api.example.com/v1/chat/completions"
    assert found["models"].url == "https://api.example.com/v1/models"
    assert found["estimate"].url == "https://openrouter.ai/api/v1/models"


def test_your_own_endpoints_are_added_and_carry_their_last_check():
    p = provider(
        "https://api.deepseek.com",
        endpoints=[{"id": "mine", "label": "Mine", "url": "https://example.com/health", "kind": "status"}],
        endpoint_checks={"mine": {"ok": True, "status": 200, "ms": 12, "note": "answered", "at": 1}},
    )
    found = {e["id"]: e for e in endpoints.public(p)}
    assert found["mine"]["source"] == "yours"
    assert found["mine"]["last_check"]["ok"] is True
    assert found["chat"]["last_check"] is None


def test_a_200_with_success_false_is_not_ok():
    """Z.ai's console API answers 200 with the error in the body; the check must not call that healthy."""
    r = httpx.Response(200, json={"success": False, "msg": "Authentication parameter not received"})
    assert endpoints._summary("other", r) == "Authentication parameter not received"


def test_zai_quota_reports_both_windows():
    payload = {"success": True, "data": {"limits": [
        {"type": "CREDIT_LIMIT", "unit": 3, "number": 5, "percentage": 0},
        {"type": "CREDIT_LIMIT", "unit": 6, "number": 1, "percentage": 50},
    ]}}
    assert endpoints._summary("other", httpx.Response(200, json=payload)) == "session 0% used · weekly 50% used"
