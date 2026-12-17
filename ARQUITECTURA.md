# Arquitectura del Sistema: HelpDesk Distribuido

## 1. Visión General

**HelpDesk Distribuido** es una plataforma de gestión de tickets de soporte y generación asíncrona de reportes analíticos diseñada bajo una arquitectura de **microservicios desacoplados** desplegados mediante Docker Compose.

El sistema separa las operaciones transaccionales rápidas (gestión CRUD de tickets vía HTTP síncrono) del procesamiento analítico intensivo (generación de reportes vía cola de mensajes en RabbitMQ y múltiples *workers* concurrentes), demostrando en ejecución real principios de **concurrencia, balanceo de carga, trazabilidad distribuida y tolerancia a fallos**.

---

## 2. Diagrama de Arquitectura

```text
                       +-----------------------------------+
                       |        Frontend (React SPA)       |
                       |            Puerto :3000           |
                       +-----------------+-----------------+
                                         | HTTP / JSON
                                         v
                       +-----------------------------------+
                       |       API Gateway (FastAPI)       |
                       |  Puerto :8000 | X-Request-ID      |
                       |  Timeouts cortos + Degradación    |
                       +--------+-----------------+--------+
                                |                 |
                 /api/tickets/* |                 | /api/reports/*
                                v                 v
             +-----------------------+     +-----------------------+
             |    Support Service    |     |    Report Service     |
             |    (FastAPI :8001)    |     |    (FastAPI :8002)    |
             |  CRUD + Seed masivo   |     |  Encola y consulta    |
             +-----------+-----------+     +----+-------------+----+
                         |                      |             | Publica tarea
                         | SQL                  | SQL         v
                         |                      |    +-------------------------+
                         |                      |    |    RabbitMQ (:5672)     |
                         |                      |    | Cola: report_jobs       |
                         |                      |    | DLQ:  report_jobs_dlq   |
                         |                      |    +-----+------+------+-----+
                         |                      |          |      |      |
                         |                      |          v      v      v (prefetch=1)
                         v                      v    +-------------------------+
             +------------------------------------+  |  Report Workers (x3)    |
             |         PostgreSQL (:5432)         |<-|  Python + Pika          |
             |     Tablas: tickets, reports       |  |  Manual ACK + worker_id |
             +------------------------------------+  +-------------------------+
```

---

## 3. Componentes y Responsabilidades

| Componente | Tecnología | Puerto | Responsabilidad principal |
| :--- | :--- | :---: | :--- |
| **Frontend** | React (Vite) | `3000` | Interfaz de usuario para gestión de tickets, carga masiva de prueba, solicitud de reportes y visualización del `worker_id` que procesó cada tarea. |
| **API Gateway** | FastAPI + HTTPX | `8000` | Punto único de entrada. Gestiona CORS, enrutamiento, inyección de cabecera `X-Request-ID`, timeouts cortos (`3s`) y degradación elegante (`503 Service Unavailable`) ante caídas parciales. |
| **Support Service** | FastAPI | `8001` | Microservicio síncrono encargado del CRUD de tickets y de un endpoint de generación masiva (*seed*) para simular carga real (ej. 5.000 tickets). |
| **Report Service** | FastAPI + Pika | `8002` | Recibe solicitudes de reportes, crea el registro en estado `PENDING`, publica el trabajo en RabbitMQ y responde de inmediato con `202 Accepted`. |
| **Message Broker** | RabbitMQ 3 | `5672` / `15672` | Desacopla la recepción de solicitudes del procesamiento. Administra la cola duradera `report_jobs` y la cola de mensajes fallidos `report_jobs_dlq` (Dead Letter Queue). |
| **Report Worker** | Python + Pika | *(sin puerto)* | Proceso en segundo plano escalable horizontalmente (`--scale report-worker=3`). Consume tareas con `prefetch_count=1`, ejecuta agregaciones SQL, registra su `hostname` (`processed_by`) y confirma con Manual ACK. |
| **Base de Datos** | PostgreSQL 16 | `5432` | Persistencia relacional para `tickets` y `reports` (con resultados almacenados en formato `JSONB`). |

---

## 4. Patrones Distribuidos Implementados

### 4.1 Escalado Horizontal y Fair Dispatch
* El servicio `report-worker` se despliega con múltiples réplicas simultáneas (`docker compose up --scale report-worker=3`).
* Cada worker configura `channel.basic_qos(prefetch_count=1)` en RabbitMQ para garantizar un reparto justo (*Fair Dispatch*): ningún worker recibe una nueva tarea mientras no haya confirmado la anterior.

### 4.2 Trazabilidad Distribuida (`X-Request-ID` y `processed_by`)
* El **API Gateway** genera un UUID único (`X-Request-ID`) por cada petición entrante, lo propaga hacia los microservicios internos y lo devuelve en la respuesta para rastrear logs de extremo a extremo.
* Cada **Report Worker** registra su identificador de contenedor (`socket.gethostname()`) en la columna `processed_by` y el tiempo exacto de ejecución en `processing_time_ms`, permitiendo verificar visualmente en React qué instancia atendió cada reporte.

### 4.3 Tolerancia a Fallos: Manual ACK y Dead Letter Queue (DLQ)
* **Persistencia:** Las colas son duraderas (`durable=True`) y los mensajes persistentes (`delivery_mode=2`).
* **Manual ACK:** El worker envía `basic_ack` **únicamente después** de confirmar la escritura del resultado en PostgreSQL. Si un worker muere a mitad de un cálculo (`docker kill`), RabbitMQ reencola automáticamente el mensaje para que otro worker activo lo complete.
* **Dead Letter Queue (DLQ):** Si un mensaje contiene datos corruptos o falla por error irrecuperable, el worker lo rechaza sin reencolar (`basic_nack(requeue=False)`) y RabbitMQ lo redirige a `report_jobs_dlq` para inspección posterior sin bloquear la cola principal.

### 4.4 Aislamiento de Fallos en el API Gateway
* El Gateway aplica timeouts estrictos (`3.0 s`) al comunicarse con los microservicios internos.
* Si `support-service` cae, las rutas `/api/tickets/*` responden rápidamente con `503 Service Unavailable`, mientras que `/api/reports/*` y los workers continúan operando con normalidad.

---

## 5. Catálogo de Reportes Soportados

El `Report Service` y los `Report Workers` soportan cinco tipos de reportes analíticos:

1. **`SUMMARY_BY_STATUS`**: Conteo y porcentaje de tickets agrupados por estado (`OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`).
2. **`SUMMARY_BY_PRIORITY`**: Distribución de tickets por nivel de prioridad (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`).
3. **`SUMMARY_BY_CATEGORY`**: Volumen de incidencias por categoría (`HARDWARE`, `SOFTWARE`, `REDES`, `GENERAL`, etc.).
4. **`SLA_CRITICAL_AUDIT`**: Auditoría de tickets críticos y de alta prioridad aún abiertos o en progreso, ordenados por antigüedad.
5. **`FULL_METRICS`**: Reporte integral pesado que consolida todas las métricas anteriores, tiempos promedio y resumen por solicitante (ideal para demostrar procesamiento paralelo con múltiples workers).

---

## 6. Contratos de API (Gateway `:8000`)

| Método | Endpoint | Servicio destino | Descripción |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | API Gateway | Verifica el estado del Gateway y de los microservicios conectados. |
| `GET` | `/api/tickets` | Support Service | Lista tickets con filtros opcionales (`status`, `priority`, `category`, `limit`). |
| `POST` | `/api/tickets` | Support Service | Crea un ticket individual (`201 Created`). |
| `POST` | `/api/tickets/seed` | Support Service | Genera tickets sintéticos masivos (ej. `?count=5000`) para pruebas de carga. |
| `GET` | `/api/tickets/{id}` | Support Service | Consulta el detalle de un ticket. |
| `PATCH` | `/api/tickets/{id}` | Support Service | Actualiza estado, prioridad o descripción. |
| `DELETE` | `/api/tickets/{id}` | Support Service | Elimina un ticket (`204 No Content`). |
| `POST` | `/api/reports` | Report Service | Encola un nuevo reporte en RabbitMQ (`202 Accepted`). |
| `GET` | `/api/reports` | Report Service | Lista todos los reportes con su estado, `processed_by` y `processing_time_ms`. |
| `GET` | `/api/reports/{id}` | Report Service | Consulta el estado y el resultado `JSONB` de un reporte específico. |