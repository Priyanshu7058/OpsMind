import logging
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

from telemetry import setup_telemetry

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
setup_telemetry("orders")  # must come after basicConfig
HTTPXClientInstrumentor().instrument()
logger = logging.getLogger("orders")

PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://payments:8000")
PAYMENTS_TIMEOUT = float(os.getenv("PAYMENTS_TIMEOUT", "2.0"))

app = FastAPI()
FastAPIInstrumentor.instrument_app(app, excluded_urls="health")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/order")
def create_order():
    start = time.time()
    try:
        resp = httpx.post(f"{PAYMENTS_URL}/pay", timeout=PAYMENTS_TIMEOUT)
        resp.raise_for_status()
    except httpx.TimeoutException:
        logger.error("payments timed out after %.1fs", PAYMENTS_TIMEOUT)
        raise HTTPException(status_code=504, detail="payments timed out")
    except httpx.HTTPError as exc:
        logger.error("payments call failed: %s", exc)
        raise HTTPException(status_code=502, detail="payments unavailable")

    elapsed_ms = (time.time() - start) * 1000
    logger.info("order created in %.0f ms", elapsed_ms)
    return {"status": "order_created", "payment": resp.json()["status"]}
