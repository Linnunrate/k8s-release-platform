from fastapi import APIRouter, HTTPException

from app.services.k8s import cluster_health

router = APIRouter(prefix="/api/v1/k8s", tags=["k8s"])


@router.get("/health")
def k8s_health():
    try:
        return cluster_health()
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"kubernetes unavailable: {exc}"
        ) from exc
