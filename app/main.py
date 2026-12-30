from fastapi import FastAPI

from app.api.main import api_router
from app.api.routes import health
from app.core.config import settings
from app.startup import lifespan

# def custom_generate_unique_id(route: APIRoute) -> str:
#     return f"{route.tags[0]}-{route.name}"


app = FastAPI(
    title="Trusty Rex",
    # openapi_url=f"{settings.API_V1_STR}/openapi.json",
    # generate_unique_id_function=custom_generate_unique_id,
    lifespan=lifespan,
    # Keep accepting JSON bodies from clients that send no Content-Type header.
    strict_content_type=False,
)

app.include_router(api_router, prefix=settings.API_V1_STR)
app.include_router(health.router)
