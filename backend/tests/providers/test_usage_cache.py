"""Cached prompt tokens: the same number whichever way a provider reports it, and an old database keeps working."""

import pytest
from sqlalchemy import inspect, text

from app.foundation.db import engine, init_db
from app.providers import client as providers


@pytest.mark.parametrize(
    "usage,cached",
    [
        ({"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 60}}, 60),  # OpenAI style
        ({"prompt_tokens": 100, "prompt_cache_hit_tokens": 40, "prompt_cache_miss_tokens": 60}, 40),  # DeepSeek style
        ({"prompt_tokens": 100, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 70}, 30),  # Anthropic style
        ({"prompt_tokens": 100, "cache_creation_input_tokens": 70}, 0),  # writing the cache is not a hit
        ({"prompt_tokens": 100, "prompt_tokens_details": None}, 0),
        ({"prompt_tokens": 100}, 0),
        ({}, 0),
    ],
)
def test_cached_tokens_are_read_from_every_known_shape(usage, cached):
    assert providers.cached_tokens(usage) == cached


def test_an_older_database_gains_the_column_and_can_record_usage():
    with engine.begin() as c:
        c.execute(text("ALTER TABLE usageevent DROP COLUMN cached_prompt_tokens"))
    init_db()
    assert "cached_prompt_tokens" in {col["name"] for col in inspect(engine).get_columns("usageevent")}
    providers.record_usage(None, "cache-test-model", 10, 2, 5, False, None, cached_prompt=7)
    with engine.begin() as c:
        row = c.execute(
            text("SELECT cached_prompt_tokens FROM usageevent WHERE model = 'cache-test-model' ORDER BY id DESC LIMIT 1")
        ).scalar()
        c.execute(text("DELETE FROM usageevent WHERE model = 'cache-test-model'"))
    assert row == 7
