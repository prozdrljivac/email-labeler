from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="Email Labeler", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    return app
