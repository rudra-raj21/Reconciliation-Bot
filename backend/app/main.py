import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes_analytics import router as analytics_router
from app.api.routes_cases import router as cases_router
from app.api.routes_comms import router as comms_router
from app.api.routes_comms import warehouse_router
from app.api.routes_config import router as config_router
from app.api.routes_demo import router as demo_router
from app.api.routes_documents import router as documents_router
from app.api.routes_events import router as events_router
from app.api.routes_policies import router as policies_router
from app.config import settings
from app.db.seed import seed_database
from app.db.session import Base, SessionLocal, engine, ensure_sqlite_schema_compatible
from app.services.imap_poller import run_imap_poller_loop
from app.services.runtime_settings import load_runtime_settings
from app.services.sla_worker import run_sla_worker_loop
from synthetic_gen.generator import generate_all_demo_artifacts


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.generated_dir.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    ensure_sqlite_schema_compatible(engine)
    with SessionLocal() as db:
        seed_database(db)
        load_runtime_settings(db)
    manifest_path = settings.generated_dir / "demo_manifest.json"
    if not manifest_path.exists():
        generate_all_demo_artifacts()

    stop_event = asyncio.Event()
    tasks: list[asyncio.Task] = [
        asyncio.create_task(run_imap_poller_loop(stop_event)),
        asyncio.create_task(run_sla_worker_loop(stop_event)),
    ]

    try:
        yield
    finally:
        stop_event.set()
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=lifespan,
)

_allow_wildcard_cors = "*" in settings.cors_origin_list
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _allow_wildcard_cors else settings.cors_origin_list,
    allow_credentials=not _allow_wildcard_cors,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(documents_router)
app.include_router(cases_router)
app.include_router(policies_router)
app.include_router(comms_router)
app.include_router(warehouse_router)
app.include_router(analytics_router)
app.include_router(demo_router)
app.include_router(events_router)
app.include_router(config_router)


@app.get("/health")
def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "demo_mock_ai": settings.demo_mock_ai,
        "gemini_model": settings.gemini_model,
    }
