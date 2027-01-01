"""Run one agent turn through the real core, adapters and extensions (without chat titles)."""

import asyncio

from app import wiring
from app.agent.adapters.model_providers import ProviderModel
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import RegistryTools, detached
from app.core import run_turn
from app.foundation.config import settings


def run_core(session_id, approve=None, should_stop=lambda: False):
    async def never(*_):
        raise AssertionError("no approval was expected")

    agent = detached(session_id)
    return asyncio.run(
        run_turn(
            session_id,
            model=ProviderModel(agent.provider_id, agent.model, session_id),
            store=SqlStore(),
            tools=RegistryTools(agent, SqlStore()),
            bus=wiring.build_bus(approve or never, titles=False),
            should_stop=should_stop,
            max_steps=settings.agent_max_steps,
        )
    )
