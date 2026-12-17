import os
import json
import time
import socket
import logging
from collections import Counter
from datetime import datetime

import httpx
import pika
import psycopg2
from psycopg2.extras import RealDictCursor, Json

WORKER_ID = os.getenv("WORKER_NAME") or f"worker-{socket.gethostname()}"

logging.basicConfig(
    level=logging.INFO,
    format=f"%(asctime)s [{WORKER_ID}] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "postgres"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "db_reportes"),
    "user": os.getenv("DB_USER", "helpdesk_user"),
    "password": os.getenv("DB_PASSWORD", "helpdesk_pass"),
}

SUPPORT_SERVICE_URL = os.getenv("SUPPORT_SERVICE_URL", "http://support-service:8001")
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "guest")
RABBITMQ_PASS = os.getenv("RABBITMQ_PASS", "guest")

MAIN_QUEUE = "report_jobs"
DLX_EXCHANGE = "report_dlx"
DLQ_QUEUE = "report_jobs_dlq"


def get_conn():
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)


def fetch_all_tickets(request_id: str | None = None) -> list[dict]:
    """Obtiene los tickets desde Microservicio 1 vía HTTP REST (sin tocar db_negocio)."""
    headers = {"X-Request-ID": request_id} if request_id else {}
    all_items = []
    offset = 0
    limit = 500

    with httpx.Client(timeout=10.0) as client:
        while True:
            resp = client.get(
                f"{SUPPORT_SERVICE_URL}/tickets",
                params={"limit": limit, "offset": offset},
                headers=headers,
            )
            resp.raise_for_status()
            payload = resp.json()
            batch = payload.get("items", [])
            all_items.extend(batch)
            if len(all_items) >= payload.get("total", 0) or not batch:
                break
            offset += limit

    return all_items


def compute_report(tickets: list[dict], report_type: str) -> dict:
    """Calcula estadísticas reales sobre los tickets obtenidos por API REST."""
    total_tickets = len(tickets)

    if report_type == "SUMMARY_BY_STATUS":
        return {
            "total_tickets": total_tickets,
            "by_status": dict(Counter(t["status"] for t in tickets)),
        }

    if report_type == "SUMMARY_BY_PRIORITY":
        return {
            "total_tickets": total_tickets,
            "by_priority": dict(Counter(t["priority"] for t in tickets)),
        }

    if report_type == "SUMMARY_BY_CATEGORY":
        counts = Counter(t["category"] for t in tickets)
        return {
            "total_tickets": total_tickets,
            "by_category": dict(counts.most_common()),
        }

    if report_type == "SLA_AGING":
        now = datetime.utcnow()
        under_24h = 0
        days_1_to_7 = 0
        over_7_days = 0
        ages_hours = []

        for t in tickets:
            if t["status"] not in ("OPEN", "IN_PROGRESS"):
                continue
            created_str = str(t["created_at"]).replace("Z", "")
            created_dt = datetime.fromisoformat(created_str).replace(tzinfo=None)
            age_h = max(0.0, (now - created_dt).total_seconds() / 3600.0)
            ages_hours.append(age_h)
            if age_h <= 24:
                under_24h += 1
            elif age_h <= 24 * 7:
                days_1_to_7 += 1
            else:
                over_7_days += 1

        avg_age = round(sum(ages_hours) / len(ages_hours), 2) if ages_hours else 0.0
        return {
            "total_tickets": total_tickets,
            "active_tickets_aging": {
                "under_24h": under_24h,
                "days_1_to_7": days_1_to_7,
                "over_7_days": over_7_days,
                "avg_age_hours": avg_age,
            },
        }

    if report_type == "FULL_METRICS":
        return {
            "total_tickets": total_tickets,
            "by_status": compute_report(tickets, "SUMMARY_BY_STATUS")["by_status"],
            "by_priority": compute_report(tickets, "SUMMARY_BY_PRIORITY")["by_priority"],
            "by_category": compute_report(tickets, "SUMMARY_BY_CATEGORY")["by_category"],
            "active_tickets_aging": compute_report(tickets, "SLA_AGING")["active_tickets_aging"],
        }

    raise ValueError(f"Tipo de reporte desconocido: {report_type}")


def process_message(ch, method, properties, body):
    start_time = time.perf_counter()
    report_id = None

    try:
        data = json.loads(body.decode("utf-8"))
        report_id = data["report_id"]
        report_type = data["report_type"]
        delay_seconds = int(data.get("delay_seconds", 2))
        simulate_error = bool(data.get("simulate_error", False))
        request_id = data.get("request_id")

        logger.info("Tomando trabajo report_id=%s type=%s (delay=%ss)", report_id, report_type, delay_seconds)

        # 1. Marcar PROCESSING y registrar fecha de inicio + worker
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE reports
                SET status = 'PROCESSING',
                    processed_by = %s,
                    started_at = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (WORKER_ID, report_id),
            )
            conn.commit()

        if delay_seconds > 0:
            time.sleep(delay_seconds)

        if simulate_error:
            raise RuntimeError("Error simulado para verificación de Dead Letter Queue (DLQ).")

        # 2. Consultar tickets al Microservicio 1 vía HTTP REST (VM1)
        tickets = fetch_all_tickets(request_id)
        result = compute_report(tickets, report_type)
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)

        # 3. Guardar resultado en db_reportes y marcar COMPLETED
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE reports
                SET status = 'COMPLETED',
                    processed_by = %s,
                    processing_time_ms = %s,
                    result = %s,
                    completed_at = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (WORKER_ID, elapsed_ms, Json(result), report_id),
            )
            conn.commit()

        ch.basic_ack(delivery_tag=method.delivery_tag)
        logger.info("Completado report_id=%s (%s tickets) en %sms", report_id, len(tickets), elapsed_ms)

    except Exception as exc:
        logger.error("Error procesando report_id=%s: %s -> enviando a DLQ", report_id, exc)
        if report_id:
            try:
                with get_conn() as conn, conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE reports
                        SET status = 'FAILED',
                            processed_by = %s,
                            error_message = %s,
                            completed_at = CURRENT_TIMESTAMP
                        WHERE id = %s;
                        """,
                        (WORKER_ID, str(exc), report_id),
                    )
                    conn.commit()
            except Exception as db_exc:
                logger.error("No se pudo actualizar estado FAILED en DB: %s", db_exc)

        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def start_worker():
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASS)
    params = pika.ConnectionParameters(host=RABBITMQ_HOST, credentials=credentials, heartbeat=60)

    while True:
        try:
            logger.info("Conectando a RabbitMQ en %s...", RABBITMQ_HOST)
            connection = pika.BlockingConnection(params)
            channel = connection.channel()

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

            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue=MAIN_QUEUE, on_message_callback=process_message, auto_ack=False)

            logger.info("Listo y esperando mensajes en '%s'...", MAIN_QUEUE)
            channel.start_consuming()
        except Exception as exc:
            logger.warning("Conexión perdida (%s). Reintentando en 3s...", exc)
            time.sleep(3)


if __name__ == "__main__":
    start_worker()
