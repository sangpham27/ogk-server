from fastapi import FastAPI

app = FastAPI(title="Open Guard Kids Server")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
