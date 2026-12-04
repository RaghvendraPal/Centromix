from app.integrations.base import Integration, MenuItem

from .router import router

integration = Integration(
    id="github",
    menu=[MenuItem("My repositories", "github_repos", "📚"), MenuItem("Pull requests", "github_prs", "🔀"),
          MenuItem("Review comments", "github_reviews", "💬")],
    router=router,
)
