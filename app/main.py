from fastapi import FastAPI

from app.api.k8s import router as k8s_router

app = FastAPI(title="K8s Release Platform")
app.include_router(k8s_router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "k8s-release-platform"}
