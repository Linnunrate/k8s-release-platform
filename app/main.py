from fastapi import FastAPI

app = FastAPI(title="K8s Release Platform")


@app.get("/health")
def health():
    return {"status": "ok", "service": "k8s-release-platform"}
