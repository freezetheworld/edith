from app.agent.registry import tool
from app.agent.types import ToolContext, ToolResult


@tool(
    "ask_user",
    "Stop and ask the person something: a sign-in or captcha they must do in the browser, or a decision that is theirs. "
    "Their reply arrives as the next message.",
    {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]},
)
async def ask_user(args: dict, ctx: ToolContext) -> ToolResult:
    return ToolResult(
        text="Asked the person. Waiting for their reply.",
        summary="Asked you",
        ends_turn=True,
        waits=True,
        reply=str(args.get("message", "")),
    )
