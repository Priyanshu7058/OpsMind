import logging
import os
import random
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from psycopg_pool import ConnectionPool, PoolTimeout

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("payments")

DB_HOST = os.getenv("DB_HOST", "db")
DB_NAME = os.getenv("DB_NAME", "appdb")
DB_USER = os.getenv("DB_USER", "app")
DB_PASSWORD = os.getenv("DB_PASSWORD", "app")
POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))
POOL_TIMEOUT = float(os.getenv("DB_POOL_TIMEOUT", "1.5"))

conninfo = f"host={DB_HOST} dbname={DB_NAME} user={DB_USER} password={DB_PASSWORD}"
pool = ConnectionPool(
    conninfo,
    min_size=POOL_SIZE,
    max_size=POOL_SIZE,
    timeout=POOL_TIMEOUT,
    open=False,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open(wait=True, timeout=30)
    with pool.connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                id SERIAL PRIMARY KEY,
                amount NUMERIC(10, 2) NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
    logger.info("connected to db at %s, pool size=%d", DB_HOST, POOL_SIZE)
    yield
    pool.close()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/pool")
def pool_stats():
    return pool.get_stats()


@app.post("/pay")
def pay():
    start = time.time()
    amount = round(random.uniform(5, 500), 2)
    try:
        with pool.connection() as conn:
            conn.execute("INSERT INTO payments (amount) VALUES (%s)", (amount,))
            time.sleep(random.uniform(0.05, 0.2))  # simulated work, connection is held
    except PoolTimeout:
        logger.error(
            "connection pool exhausted: waited %.1fs for a free connection", POOL_TIMEOUT
        )
        raise HTTPException(status_code=503, detail="database busy")

    elapsed_ms = (time.time() - start) * 1000
    logger.info("payment of %.2f processed in %.0f ms", amount, elapsed_ms)
    return {"status": "paid", "amount": amount}
