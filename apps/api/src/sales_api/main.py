from fastapi import FastAPI
from pydantic import BaseModel
from sales_core.settings import Settings


class Health(BaseModel):
    status: str
    app_version: str


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings()
    app = FastAPI(title="sales-agent")

    @app.get("/healthz")
    def healthz() -> Health:
        return Health(status="ok", app_version=resolved.app_version)

    return app


app = create_app()
