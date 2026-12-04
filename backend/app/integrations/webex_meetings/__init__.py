from app.integrations.base import Integration, MenuItem

from .router import router

integration = Integration(
    id="webex_meetings",
    menu=[MenuItem("Meetings", "webex_meetings_page", "🎥")],
    router=router,
)
