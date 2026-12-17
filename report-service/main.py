import os
import json
import uuid
import logging
from typing import Literal, Optional

import pika
import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, HTTPException, Header, Query, status
from pydantic import BaseModel, Field

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [report-service] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="HelpDesk - Report Service", version="1.0.0")

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "postgres"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "db_reportes"),
    "user": os.getenv("DB_USER", "helpdesk_user"),
    "password": os.getenv("DB_PASSWORD", "helpdesk_pass"),
}

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "guest")
RABBITMQ_PASS = os.getenv("RABBITMQ_PASS", "guest")

MAIN_QUEUE = "report_jobs"
DLX_EXCHANGE = "report_dlx"
DLQ_QUEUE = "report_jobs_dlq"

ReportType = Literal[
    "SUMMARY_BY_STATUS",
    "SUMMARY_BY_PRIORITY",
    "SUMMARY_BY_CATEGORY",
    "SLA_AGING",
    "FULL_METRICS",
]


def get_conn():
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)


def get_rabbit_connection():
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASS)
    params = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        credentials=credentials,
        heartbeat=60,
        blocked_connection_timeout=10,
    )
    return pika.BlockingConnection(params)


def setup_queues(channel):
    channel.exchange_declare(exchange=DLX_EXCHANGE, exchange_type="direct", durable=True)
    channel.queue_declare(queue=DLQ_QUEUE, durable=True)
    channel.queue_bind(queue=DLQ_QUEUE, exchange=DLX_EXCHANGE, routing_key=DLQ_QUEUE)
    channel.queue_declare(
        queue=MAIN_QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": DLX_EXCHANGE,
            "x-dead-letter-routing-key": DLQ_QUEUE,
        },
    )


class ReportRequest(BaseModel):
    report_type: ReportType = "FULL_METRICS"
    delay_seconds: int = Field(default=2, ge=0, le=15)
    simulate_error: bool = False


@app.get("/health")
def health():
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1;")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}")

    try:
        connection = get_rabbit_connection()
        connection.close()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"RabbitMQ error: {exc}")

    return {
        "service": "report-service",
        "status": "healthy",
        "database": "connected (db_reportes)",
        "rabbitmq": "connected",
    }


@app.post("/reports", status_code=status.HTTP_202_ACCEPTED)
def create_report(payload: ReportRequest, x_request_id: Optional[str] = Header(default=None)):
    report_id = str(uuid.uuid4())
    logger.info("POST /reports req_id=%s report_id=%s type=%s", x_request_id, report_id, payload.report_type)

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO reports (id, report_type, status)
            VALUES (%s, %s, 'PENDING')
            RETURNING id, report_type, status, processed_by, processing_time_ms,
                      created_at, started_at, completed_at;
            """,
            (report_id, payload.report_type),
        )
        report = cur.fetchone()
        conn.commit()

    message = {
        "report_id": report_id,
        "report_type": payload.report_type,
        "delay_seconds": payload.delay_seconds,
        "simulate_error": payload.simulate_error,
        "request_id": x_request_id,
    }

    try:
        connection = get_rabbit_connection()
        channel = connection.channel()
        setup_queues(channel)
        channel.basic_publish(
            exchange="",
            routing_key=MAIN_QUEUE,
            body=json.dumps(message),
            properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
        )
        connection.close()
    except Exception as exc:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE reports SET status = 'FAILED', error_message = %s WHERE id = %s;",
                (f"Error al publicar en RabbitMQ: {exc}", report_id),
            )
            conn.commit()
        raise HTTPException(status_code=503, detail=f"No se pudo encolar el reporte: {exc}")

    return report


@app.get("/reports")
def list_reports(
    report_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    x_request_id: Optional[str] = Header(default=None),
):
    logger.info("GET /reports req_id=%s status=%s", x_request_id, report_status)
    where_clause = "WHERE status = %s" if report_status else ""
    params = [report_status, limit] if report_status else [limit]

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, report_type, status, processed_by, processing_time_ms,
                   result, error_message, created_at, started_at, completed_at
            FROM reports
            {where_clause}
            ORDER BY created_at DESC
            LIMIT %s;
            """,
            params,
        )
        items = cur.fetchall()

    return {"total": len(items), "items": items}


@app.get("/reports/{report_id}")
def get_report(report_id: str, x_request_id: Optional[str] = Header(default=None)):
    logger.info("GET /reports/%s req_id=%s", report_id, x_request_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM reports WHERE id = %s;", (report_id,))
        report = cur.fetchone()
    if not report:
        raise HTTPException(status_code=404, detail="Reporte no encontrado")
    return report
