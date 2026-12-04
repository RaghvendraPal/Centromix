from app.integrations.base import Integration, MenuItem

from .router import router

integration = Integration(
    id="jira",
    menu=[
        MenuItem("Issues", "jira_issues", "📋"),
        MenuItem("Assigned", "jira_assigned", "📌"),
    ],
    router=router,
)
