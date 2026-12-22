from fastapi import FastAPI

from email_labeler.rules import RuleBook
from email_labeler.settings import Settings


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Email Labeler", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rules = RuleBook(settings.rules_path)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    return app
