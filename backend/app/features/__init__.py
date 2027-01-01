"""What the agent can do, one folder per feature: its tools, plugin, engine and API routes together.

The agent package loads first, whichever module is imported first: it imports every tool module, and a tool module that
started before that would be seen half-loaded.
"""

import app.agent  # noqa: F401
