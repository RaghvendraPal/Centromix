from app.integrations.base import Integration, MenuItem

from . import models  # noqa: F401  (registers tables)
from .router import router

integration = Integration(
    id="webex",
    menu=[
        MenuItem("Spaces", "webex_spaces", "💬"),
        MenuItem("Mentions", "webex_mentions", "📣"),
        MenuItem("Summaries", "webex_summaries", "📝"),
    ],
    router=router,
)

from . import agent_tools  # noqa: E402,F401  (registers the hub's Webex tools for the Webex agent)
