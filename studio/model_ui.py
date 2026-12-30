"""Local model-management page, also available while the synthesis model is unavailable."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .api import _require_admin
from .engines import VOICE_DESIGN_MODELS
from .models import ModelManager


def register_model_ui(app: FastAPI, manager: ModelManager) -> None:
    @app.get("/models", include_in_schema=False, response_class=HTMLResponse)
    def model_page(request: Request):
        _require_admin(request)
        return HTMLResponse(
            (manager.root / "studio/ui/models.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN"},
        )

    @app.get("/models/theme.css", include_in_schema=False)
    def model_theme(request: Request):
        _require_admin(request)
        return FileResponse(manager.root / "studio/ui/studio-theme.css", media_type="text/css")

    @app.get("/models/state", include_in_schema=False)
    def model_state(request: Request):
        _require_admin(request)
        return manager.status()

    @app.post("/models/{version}/select/{revision}", include_in_schema=False)
    def select_model(version: str, revision: str, request: Request):
        _require_admin(request)
        try:
            manager.select(version, revision)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True}

    def design_sessions():
        if manager.sessions is None or manager.sessions.main_choice.version in VOICE_DESIGN_MODELS:
            raise HTTPException(status_code=409, detail="请先启用一个主模型，再配置双模型。")
        return manager.sessions

    @app.get("/models/design/{version}/{revision}/assessment", include_in_schema=False)
    def assess_design(version: str, revision: str, request: Request):
        _require_admin(request)
        sessions = design_sessions()
        try:
            return sessions.check(sessions.resolve_design(version, revision))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/models/design/{version}/{revision}/{mode}", include_in_schema=False)
    def enable_design(version: str, revision: str, mode: str, request: Request):
        _require_admin(request)
        sessions = design_sessions()
        try:
            sessions.configure(sessions.resolve_design(version, revision), mode)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/models/design/disable", include_in_schema=False)
    def disable_design(request: Request):
        _require_admin(request)
        try:
            design_sessions().disable()
        except OSError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/models/{version}/{action}", include_in_schema=False)
    def model_task(version: str, action: str, request: Request):
        _require_admin(request)
        try:
            manager.request(version, action)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

def run_setup(manager: ModelManager, host: str, port: int) -> None:
    import uvicorn

    from .manual import register_manual

    app = FastAPI()
    register_manual(app, manager.root)
    register_model_ui(app, manager)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/models")

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok", "service": "IndexTTS Studio", "model_ready": False}

    @app.api_route("/api/v1/{path:path}", methods=["GET", "POST"], include_in_schema=False)
    def model_unavailable(path: str):
        raise HTTPException(status_code=503, detail="模型尚未就绪。请在 /models 下载或选择模型并重启。")

    uvicorn.run(app, host=host, port=port)
