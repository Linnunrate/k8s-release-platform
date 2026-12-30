from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.k8s import router as k8s_router
from app.api.releases import router as releases_router
from app.api.resources import router as resources_router

app = FastAPI(title="K8s Release Platform")
app.include_router(k8s_router)
app.include_router(resources_router)
app.include_router(releases_router)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/")
def index():
    return RedirectResponse("/releases")


@app.get("/releases", response_class=HTMLResponse)
def releases_page():
    html = (STATIC_DIR / "releases.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.get("/health")
def health():
    return {"status": "ok", "service": "k8s-release-platform"}
