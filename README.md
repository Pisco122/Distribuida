# HelpDesk Distribuido — Arquitectura de Microservicios

Aplicación web distribuida basada en microservicios contenerizados, desplegada en dos máquinas virtuales independientes con Linux Mint (base Ubuntu 24.04 LTS). Implementa comunicación síncrona mediante API REST (HTTP/JSON) y procesamiento asíncrono concurrente mediante RabbitMQ (AMQP) bajo el patrón *Competing Consumers*.

## Arquitectura del Sistema

| Nodo | IP | Servicios / Contenedores | Puertos |
| :--- | :--- | :--- | :--- |
| **VM1 — Nodo de Aplicación** | `192.168.122.54` | Frontend (React + Bootstrap 5), API Gateway (FastAPI), `support-service` (FastAPI), PostgreSQL 16 (`db_negocio`, `db_reportes`) | `3000`, `8000`, `8001`, `5432` |
| **VM2 — Nodo de Procesamiento** | `192.168.122.47` | `report-service` (FastAPI), RabbitMQ 3 (Management), `worker-1`, `worker-2` | `8002`, `5672`, `15672` |

### Flujo de Comunicación
* **Síncrono (HTTP / REST / JSON):**
  * Frontend → API Gateway (`:8000`) → `support-service` (VM1) y `report-service` (VM2).
  * Los Workers consultan los tickets a `support-service` vía HTTP REST, respetando el aislamiento de bases de datos (sin acceso directo a `db_negocio`).
  * Trazabilidad distribuida mediante cabecera `X-Request-ID` y degradación elegante (`503 Service Unavailable`) ante caídas parciales.
* **Asíncrono (AMQP / RabbitMQ):**
  * `report-service` registra la solicitud en `db_reportes` con estado `PENDING`, publica el mensaje persistente en la cola `report_jobs` y responde `202 Accepted`.
  * `worker-1` y `worker-2` consumen en paralelo con reparto justo (`prefetch_count=1`), confirmación manual (*Manual ACK*) y desvío de errores hacia *Dead Letter Queue* (`report_jobs_dlq`).

## Tecnologías Utilizadas
* **Virtualización y SO:** QEMU/KVM · Linux Mint (base Ubuntu 24.04 LTS)
* **Contenedores:** Docker Engine · Docker Compose v2
* **Frontend:** React 18 · Vite · Bootstrap 5
* **Backend:** Python 3.11 · FastAPI · Uvicorn · HTTPX
* **Persistencia:** PostgreSQL 16 (`db_negocio` y `db_reportes`)
* **Mensajería:** RabbitMQ 3 (AMQP · Pika)
* **Control de versiones:** Git

## Estructura del Proyecto

```text
helpdesk-distribuido/
├── api-gateway/           # Puerta de entrada única, CORS, X-Request-ID y aislamiento 503
├── support-service/       # Microservicio 1: CRUD de tickets sobre db_negocio
├── report-service/        # Microservicio 2 (main.py) y Workers consumidores (worker.py)
├── frontend/              # SPA en React + Vite + Bootstrap 5 con módulo de benchmark
├── db/init.sql            # Inicialización de bases de datos independientes (db_negocio y db_reportes)
├── docker-compose.vm1.yml # Orquestación del Nodo 1 (Aplicación)
├── docker-compose.vm2.yml # Orquestación del Nodo 2 (Procesamiento)
├── .gitignore
└── README.md
