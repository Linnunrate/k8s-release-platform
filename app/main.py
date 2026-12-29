from fastapi import FastAPI

from app.api.k8s import router as k8s_router
from app.api.releases import router as releases_router
from app.api.resources import router as resources_router

app = FastAPI(title="K8s Release Platform")
app.include_router(k8s_router)
app.include_router(resources_router)
app.include_router(releases_router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "k8s-release-platform"}
