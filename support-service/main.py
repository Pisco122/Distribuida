import os
import random
import logging
from datetime import datetime, timedelta
from typing import Literal, Optional

import psycopg2
from psycopg2.extras import RealDictCursor, execute_values
from fastapi import FastAPI, HTTPException, Header, Query, status
from pydantic import BaseModel, Field

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [support-service] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="HelpDesk - Support Service", version="1.0.0")

# --- Configuración de conexión a PostgreSQL por variables de entorno ---
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "postgres"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "helpdesk_db"),
    "user": os.getenv("DB_USER", "helpdesk_user"),
    "password": os.getenv("DB_PASSWORD", "helpdesk_pass"),
}

PriorityType = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
StatusType = Literal["OPEN", "IN_PROGRESS", "RESOLVED", "CLOSED"]


def get_conn():
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)


# --- Modelos de entrada (validación automática con Pydantic) ---
class TicketCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=150)
    description: str = Field(..., min_length=3)
    category: str = Field(default="GENERAL", max_length=50)
    priority: PriorityType = "MEDIUM"
    requester: str = Field(..., min_length=3, max_length=100)


class TicketUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=3, max_length=150)
    description: Optional[str] = Field(default=None, min_length=3)
    category: Optional[str] = Field(default=None, max_length=50)
    priority: Optional[PriorityType] = None
    status: Optional[StatusType] = None


# --- Endpoints ---
@app.get("/health")
def health():
    """Verifica que el servicio y su conexión a PostgreSQL estén operativos."""
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1;")
        return {"service": "support-service", "status": "healthy", "database": "connected"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}")


@app.get("/tickets")
def list_tickets(
    ticket_status: Optional[StatusType] = Query(default=None, alias="status"),
    priority: Optional[PriorityType] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    x_request_id: Optional[str] = Header(default=None),
):
    logger.info("GET /tickets req_id=%s status=%s priority=%s", x_request_id, ticket_status, priority)
    filters = []
    params = []

    if ticket_status:
        filters.append("status = %s")
        params.append(ticket_status)
    if priority:
        filters.append("priority = %s")
        params.append(priority)

    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
    params.extend([limit, offset])

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, title, description, category, priority, status,
                   requester, created_at, updated_at
            FROM tickets
            {where_clause}
            ORDER BY id DESC
            LIMIT %s OFFSET %s;
            """,
            params,
        )
        items = cur.fetchall()

        cur.execute(f"SELECT COUNT(*) AS total FROM tickets {where_clause};", params[:-2])
        total = cur.fetchone()["total"]

    return {"total": total, "limit": limit, "offset": offset, "items": items}


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, x_request_id: Optional[str] = Header(default=None)):
    logger.info("GET /tickets/%s req_id=%s", ticket_id, x_request_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_id,))
        ticket = cur.fetchone()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket no encontrado")
    return ticket


@app.post("/tickets", status_code=status.HTTP_201_CREATED)
def create_ticket(payload: TicketCreate, x_request_id: Optional[str] = Header(default=None)):
    logger.info("POST /tickets req_id=%s title=%s", x_request_id, payload.title)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tickets (title, description, category, priority, requester)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING *;
            """,
            (
                payload.title,
                payload.description,
                payload.category.upper(),
                payload.priority,
                payload.requester,
            ),
        )
        ticket = cur.fetchone()
        conn.commit()
    return ticket


@app.patch("/tickets/{ticket_id}")
def update_ticket(
    ticket_id: int,
    payload: TicketUpdate,
    x_request_id: Optional[str] = Header(default=None),
):
    logger.info("PATCH /tickets/%s req_id=%s", ticket_id, x_request_id)
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No se enviaron campos para actualizar")

    if "category" in updates and updates["category"]:
        updates["category"] = updates["category"].upper()

    set_clauses = [f"{col} = %s" for col in updates.keys()]
    set_clauses.append("updated_at = CURRENT_TIMESTAMP")
    params = list(updates.values()) + [ticket_id]

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE tickets SET {', '.join(set_clauses)} WHERE id = %s RETURNING *;",
            params,
        )
        ticket = cur.fetchone()
        conn.commit()

    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket no encontrado")
    return ticket


@app.delete("/tickets/{ticket_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_ticket(ticket_id: int, x_request_id: Optional[str] = Header(default=None)):
    logger.info("DELETE /tickets/%s req_id=%s", ticket_id, x_request_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM tickets WHERE id = %s RETURNING id;", (ticket_id,))
        deleted = cur.fetchone()
        conn.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Ticket no encontrado")
    return None


@app.post("/tickets/seed", status_code=status.HTTP_201_CREATED)
def seed_tickets(
    count: int = Query(default=500, ge=10, le=5000),
    x_request_id: Optional[str] = Header(default=None),
):
    """Genera tickets aleatorios en lote para pruebas de carga y reportes pesados."""
    logger.info("POST /tickets/seed req_id=%s count=%s", x_request_id, count)
    categories = ["HARDWARE", "SOFTWARE", "REDES", "ACCESOS", "IMPRESION", "GENERAL"]
    priorities = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    statuses = ["OPEN", "IN_PROGRESS", "RESOLVED", "CLOSED"]
    requesters = [
        "ana.gomez@empresa.com",
        "carlos.ruiz@empresa.com",
        "soporte.sucursal@empresa.com",
        "ventas01@empresa.com",
        "finanzas@empresa.com",
    ]
    titles = [
        "Error de conexión en ERP",
        "Solicitud de reseteo de contraseña",
        "Fallo en impresora térmica de caja",
        "Lentitud en red corporativa",
        "Actualización de permisos Active Directory",
        "Monitor sin señal en estación de trabajo",
    ]

    now = datetime.utcnow()
    rows = []
    for i in range(count):
        created = now - timedelta(hours=random.randint(1, 24 * 30))
        cat = random.choice(categories)
        prio = random.choices(priorities, weights=[25, 40, 25, 10])[0]
        st = random.choices(statuses, weights=[30, 25, 25, 20])[0]
        rows.append((
            f"{random.choice(titles)} #{random.randint(100, 9999)}",
            f"Incidente generado automáticamente para pruebas de carga (lote {i + 1}).",
            cat,
            prio,
            st,
            random.choice(requesters),
            created,
            created,
        ))

    with get_conn() as conn, conn.cursor() as cur:
        execute_values(
            cur,
            """
            INSERT INTO tickets
                (title, description, category, priority, status, requester, created_at, updated_at)
            VALUES %s;
            """,
            rows,
        )
        conn.commit()

    return {"inserted": count, "message": f"Se insertaron {count} tickets de prueba."}
