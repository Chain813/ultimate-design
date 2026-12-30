"""FastAPI Desktop Sidecar Entrypoint for UltimateDESIGN v7.2+.

Assembles all 9 domain routers, JSONResponse, GZip & CORS middlewares,
static directory mounts (/static, /output, /assets, and production React SPA dist),
and the optional Electron parent-process watchdog thread.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import ctypes
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, ORJSONResponse
from fastapi.staticfiles import StaticFiles

from desktop.backend.deps import is_valid_session_token_request, verify_session_token
from desktop.backend.routers import (
    building_extract,
    copilot,
    delivery_skills,
    detail_aigc,
    diagnosis,
    gis_catalog,
    nano_banana,
    project_layers,
    project_materials,
    project_overlays,
    regional_clip,
    site_assets,
    strategy_plan,
    system,
    urban_draw,
    urban_draw_chat_sync,
)
from src.config.paths import ROOT_DIR, get_writable_output_dir

logger = logging.getLogger("ultimateDESIGN.backend.main")


def _is_parent_alive(pid: int) -> bool:
    """Check whether parent process `pid` is still alive without sending destructive signals."""
    if pid <= 0:
        return True
    if os.name == "nt":
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False


def _start_parent_watchdog_if_configured() -> None:
    """Start a daemon thread monitoring `UD_PARENT_PID` every 3s if configured."""
    raw_pid = os.environ.get("UD_PARENT_PID", "").strip()
    if not raw_pid or not raw_pid.isdigit():
        return
    parent_pid = int(raw_pid)
    if parent_pid <= 0:
        return

    def _watchdog_loop() -> None:
        logger.info("Parent process watchdog started for PID %d", parent_pid)
        while True:
            time.sleep(3.0)
            if not _is_parent_alive(parent_pid):
                logger.warning("Parent process %d exited; terminating Python Sidecar.", parent_pid)
                os._exit(0)

    t = threading.Thread(target=_watchdog_loop, name="ud_parent_watchdog", daemon=True)
    t.start()


def _ensure_static_directories() -> None:
    """Ensure writable output directories exist (safe even when ROOT_DIR is read-only under Program Files)."""
    out_dir = get_writable_output_dir()
    for sub in ("deliverables", "aigc", "aigc/previews", "copilot", "nano_banana/uploads", "nano_banana/outputs"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)
    for rel in ("static", "assets"):
        try:
            (ROOT_DIR / rel).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


_spatial_warmup_started = False
_spatial_warmup_done = threading.Event()


def _warmup_spatial_engine_bg() -> None:
    """Restore active custom project context in background so `/api/v1/system/health` responds immediately."""
    try:
        from src.core.spatial_engine_v2 import DEFAULT_PROJECT_ID, get_spatial_engine_v2

        engine = get_spatial_engine_v2()
        active = engine.get_active_project()
        if active["project_id"] != DEFAULT_PROJECT_ID:
            engine.switch_project(active["project_id"])
            system._sync_custom_site_context(engine, active)
    except Exception:
        logger.exception("Background spatial engine warmup failed.")
    finally:
        _spatial_warmup_done.set()


@asynccontextmanager
async def _lifespan(app: FastAPI):
    global _spatial_warmup_started
    _ensure_static_directories()
    _start_parent_watchdog_if_configured()
    _spatial_warmup_done.clear()
    _spatial_warmup_started = True
    threading.Thread(
        target=_warmup_spatial_engine_bg,
        name="ud_spatial_warmup",
        daemon=True,
    ).start()
    yield


def _is_allowed_host(host: str | None) -> bool:
    """Validate Host header against loopback names to defeat DNS Rebinding attacks."""
    if not host:
        return False
    clean = host.strip().lower()
    if not clean or any(ch in clean for ch in ("\r", "\n", "\x00", "/", "\\", "@", " ")):
        return False
    if clean.startswith("[::1]"):
        rest = clean[5:]
        if not rest:
            return True
        return rest.startswith(":") and len(rest) > 1 and rest[1:].isdigit()
    if ":" in clean:
        hostname, port = clean.rsplit(":", 1)
        if not port or not port.isdigit():
            return False
    else:
        hostname = clean
    return hostname in {"127.0.0.1", "localhost", "testserver"}


def create_app() -> FastAPI:
    """Create and configure the UltimateDESIGN Desktop Sidecar application."""
    os.environ.setdefault("UD_DESKTOP_MODE", "1")
    _ensure_static_directories()

    from src.__version__ import __version__

    application = FastAPI(
        title=f"UltimateDESIGN v{__version__} Desktop Sidecar",
        description="Local High-Performance Urban Planning & Spatial Computing Desktop Sidecar API",
        version=__version__,
        default_response_class=JSONResponse,
        lifespan=_lifespan,
    )

    @application.middleware("http")
    async def keep_request_project(request, call_next):
        from src.core.runtime_adapter import bind_project, get_active_project_id

        route = request.url.path
        if route.startswith("/api/v1/") and not route.startswith("/api/v1/system/") and route != "/api/v1/assets/ingest/restore-default":
            if _spatial_warmup_started and not _spatial_warmup_done.is_set():
                await asyncio.to_thread(_spatial_warmup_done.wait, 15.0)
            with bind_project(get_active_project_id()):
                return await call_next(request)
        return await call_next(request)

    @application.middleware("http")
    async def protect_output_static(request, call_next):
        route = request.url.path
        if (route == "/output" or route.startswith("/output/")) and request.method.upper() != "OPTIONS":
            if not is_valid_session_token_request(request):
                return JSONResponse(status_code=401, content={"detail": "未授权的桌面会话请求"})
        return await call_next(request)

    # 1. Middlewares: GZip, Loopback/Electron CORS & DNS Rebinding Host Guard
    application.add_middleware(GZipMiddleware, minimum_size=1024)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1",
            "http://localhost",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:4173",
            "http://localhost:4173",
            "app://ultimatedesign",
        ],
        allow_origin_regex=r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|app://ultimatedesign)$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-UD-Token",
            "Content-Disposition",
            "Retry-After",
            "X-UD-GB45438-Standard",
            "X-UD-Target-CRS",
            "X-UD-Roundtrip-Passed",
            "X-UD-Scene-Id",
            "X-UD-Export-Format",
            "X-UD-Contradiction-Count",
            "X-UD-Bundle-Id",
        ],
    )

    @application.middleware("http")
    async def validate_host_header(request, call_next):
        if not _is_allowed_host(request.headers.get("host")):
            return JSONResponse(status_code=403, content={"detail": "禁止非本机 Host 访问"})
        return await call_next(request)

    # 2. Domain Routers (9 Routers)
    # Note: `system.router` keeps `/api/v1/system/health` public for startup health polling
    # and enforces `verify_session_token` on its other endpoints.
    application.include_router(system.router)
    from desktop.backend.routers.harness_r0 import router as harness_r0_router
    application.include_router(harness_r0_router)
    from desktop.backend.routers.harness_r1 import router as harness_r1_router
    application.include_router(harness_r1_router)
    from desktop.backend.routers.harness_sp1 import router as harness_sp1_router
    application.include_router(harness_sp1_router)
    from desktop.backend.routers.harness_sp2 import router as harness_sp2_router
    application.include_router(harness_sp2_router)
    from desktop.backend.routers.harness_s4 import router as harness_s4_router
    application.include_router(harness_s4_router)
    from desktop.backend.routers.harness_s6 import router as harness_s6_router
    application.include_router(harness_s6_router)
    from desktop.backend.routers.harness_s5 import router as harness_s5_router
    application.include_router(harness_s5_router)
    from desktop.backend.routers.harness_orchestrator import router as harness_orchestrator_router
    application.include_router(harness_orchestrator_router)
    from desktop.backend.routers.harness_agent import router as harness_agent_router
    application.include_router(harness_agent_router)
    try:
        from desktop.backend.routers.harness_planning import router as harness_planning_router
        application.include_router(harness_planning_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_district import router as harness_district_router
        application.include_router(harness_district_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_engineering import router as harness_engineering_router
        application.include_router(harness_engineering_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_health import router as harness_health_router
        application.include_router(harness_health_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_cartography import router as harness_cartography_router
        application.include_router(harness_cartography_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_cognition import router as harness_cognition_router
        application.include_router(harness_cognition_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_modeling import router as harness_modeling_router
        application.include_router(harness_modeling_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_delivery import router as harness_delivery_router
        application.include_router(harness_delivery_router)
    except ModuleNotFoundError:
        pass
    try:
        from desktop.backend.routers.harness_figures import router as harness_figures_router
        application.include_router(harness_figures_router)
    except ModuleNotFoundError:
        pass
    application.include_router(project_layers.router)
    application.include_router(project_materials.router)
    application.include_router(project_overlays.router)
    application.include_router(regional_clip.router)
    application.include_router(
        site_assets.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        diagnosis.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        strategy_plan.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        detail_aigc.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        delivery_skills.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        copilot.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        gis_catalog.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        building_extract.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        nano_banana.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        urban_draw.router,
        dependencies=[Depends(verify_session_token)],
    )
    application.include_router(
        urban_draw_chat_sync.router,
        dependencies=[Depends(verify_session_token)],
    )

    # 3. Static Asset Directory Mounts
    static_dir = ROOT_DIR / "static"
    output_dir = get_writable_output_dir()
    legacy_assets_dir = ROOT_DIR / "assets"

    if static_dir.exists():
        application.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    if output_dir.exists():
        application.mount("/output", StaticFiles(directory=str(output_dir)), name="output")
    if legacy_assets_dir.exists():
        application.mount(
            "/legacy-assets",
            StaticFiles(directory=str(legacy_assets_dir)),
            name="legacy_assets",
        )

    # 4. Production Frontend SPA Hosting (if `desktop/frontend/dist` exists)
    frontend_dist = ROOT_DIR / "desktop" / "frontend" / "dist"
    frontend_index = frontend_dist / "index.html"
    if frontend_dist.exists() and frontend_index.exists():
        dist_assets = frontend_dist / "assets"
        if dist_assets.exists():
            application.mount(
                "/assets",
                StaticFiles(directory=str(dist_assets)),
                name="frontend_assets",
            )

        @application.get("/", include_in_schema=False)
        def serve_spa_root():
            return FileResponse(str(frontend_index))

        application.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend_spa")
    else:
        @application.get("/", tags=["root"])
        def root_info() -> dict[str, Any]:
            return {
                "service": f"UltimateDESIGN v{__version__} Desktop Sidecar",
                "version": __version__,
                "status": "running",
                "health_url": "/api/v1/system/health",
                "docs_url": "/docs",
            }

    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("UD_HOST", "127.0.0.1")
    port = int(os.environ.get("UD_PORT", "8765"))
    uvicorn.run(app, host=host, port=port, log_level="info")
