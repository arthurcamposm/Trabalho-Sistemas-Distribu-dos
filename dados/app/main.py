from fastapi import FastAPI

app = FastAPI(title="Serviço de Dados (Placeholder)", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    """Healthcheck provisório do microsserviço de dados."""
    return {"status": "ok", "service": "dados"}
