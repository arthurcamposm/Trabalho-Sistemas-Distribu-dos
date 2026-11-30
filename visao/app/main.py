from fastapi import FastAPI

app = FastAPI(title="Serviço de Visão (Placeholder)", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    """Healthcheck provisório do microsserviço de visão."""
    return {"status": "ok", "service": "visao"}
