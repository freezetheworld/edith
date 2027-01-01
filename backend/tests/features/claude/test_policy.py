"""The permission table and the deny policy: what Claude Code may do, and what it may never read or write."""

import json

import pytest

from app.features.claude import policy


def test_each_tier_builds_the_flags_the_spec_promises():
    assert policy.tier_for("read_only", "restricted") == policy.REFUSED

    restricted = policy.build_argv("hi", policy.tier_for("ask", "restricted"), session_id="s1")
    assert "--restricted" in restricted
    assert restricted[restricted.index("--permission-mode") + 1] == "acceptEdits"

    tests = policy.build_argv("hi", policy.tier_for("ask", "tests"), session_id="s1", allowed_bash=["Bash(pytest:*)"])
    assert "--restricted" not in tests
    assert tests[tests.index("--permission-mode") + 1] == "acceptEdits"
    assert "Bash(pytest:*)" in tests and tests[tests.index("--allowedTools") + 1] == "Bash(pytest:*)"
    assert tests[tests.index("--disallowedTools") + 1 : tests.index("--disallowedTools") + 3] == ["WebFetch", "WebSearch"]

    full = policy.build_argv("hi", policy.tier_for("yolo", "full"), session_id="s1")
    assert full[full.index("--permission-mode") + 1] == "bypassPermissions"

    yolo_restricted = policy.build_argv("hi", policy.tier_for("yolo", "restricted"), session_id="s1")
    assert "--restricted" in yolo_restricted and "bypassPermissions" not in yolo_restricted

    for argv in (restricted, tests, full, yolo_restricted):
        assert "--strict-mcp-config" in argv

    with pytest.raises(ValueError):
        policy.build_argv("hi", policy.REFUSED, session_id="s1")


def test_lead_mode_adds_the_sanctuary_server_and_nothing_else():
    """docs/31 §5.1: --strict-mcp-config stays, one --mcp-config server, only mcp__sanctuary allowed, LEAD_BRIEF."""
    json_config = policy.lead_mcp_config(3, token="secret-token")
    lead = policy.build_argv("hi", policy.RESTRICTED, session_id="s1", mcp_config_json=json_config, brief=policy.LEAD_BRIEF)
    assert "--strict-mcp-config" in lead
    assert lead[lead.index("--mcp-config") + 1] == json_config
    assert lead[lead.index("--allowedTools") + 1] == "mcp__sanctuary"
    assert lead[lead.index("--append-system-prompt") + 1] == policy.LEAD_BRIEF
    server = json.loads(json_config)["mcpServers"]["sanctuary"]
    assert server["args"] == [str(policy.LEAD_MCP_SCRIPT)] and server["command"]
    assert server["env"] == {
        "SANCTUARY_URL": policy.LEAD_MCP_URL,
        "SANCTUARY_MISSION": "3",
        "SANCTUARY_API_TOKEN": "secret-token",
    }

    extra = policy.build_argv(
        "hi", policy.RESTRICTED, session_id="s1", mcp_config_json="{}", extra_allowed=["WebFetch"]
    )
    assert extra[extra.index("--allowedTools") + 1 : extra.index("--allowedTools") + 3] == ["mcp__sanctuary", "WebFetch"]

    # A sub-agent run without lead mode stays exactly what it always was: no --mcp-config, no --allowedTools.
    plain = policy.build_argv("hi", policy.RESTRICTED, session_id="s1")
    assert "--mcp-config" not in plain and "--allowedTools" not in plain and "--append-system-prompt" in plain


def test_the_environment_and_the_deny_policy_keep_secrets_out():
    env = policy.build_env(
        {
            "PATH": "/usr/bin",
            "HOME": "/home/owner",
            "USER": "owner",
            "TERM": "xterm",
            "SANCTUARY_API_TOKEN": "secret",
            "ANTHROPIC_API_KEY": "sk-secret",
            "AWS_SECRET_ACCESS_KEY": "secret",
        }
    )
    assert set(env) <= set(policy.ENV_KEYS)
    assert env["HOME"] == "/home/owner" and env["TERM"] == "xterm"
    assert not any(key.startswith("SANCTUARY_") for key in env)
    assert "ANTHROPIC_API_KEY" not in env and "AWS_SECRET_ACCESS_KEY" not in env

    deny = policy.deny_policy()["permissions"]["deny"]
    for verb in ("Read", "Edit", "Write"):
        assert f"{verb}(./**/.env)" in deny
        assert f"{verb}(./**/.env.*)" in deny
        assert f"{verb}(~/.claude/**)" in deny
