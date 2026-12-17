import os
import uuid
import asyncio
import logging

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [api-gateway] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="HelpDesk - API Gateway", version="1.0.0")

# Permitir llamadas desde el frontend React (CORS centralizado en el Gateway)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

SUPPORT_SERVICE_URL = os.getenv("SUPPORT_SERVICE_URL", "http://support-service:8001")
REPORT_SERVICE_URL = os.getenv("REPORT_SERVICE_URL", "http://report-service:8002")
GATEWAY_TIMEOUT = float(os.getenv("GATEWAY_TIMEOUT", "3.0"))


async def check_downstream(name: str, base_url: str) -> tuple[str, dict]:
    """Consulta el /health de un microservicio interno con timeout corto."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{base_url}/health")
            if resp.status_code == 200:
                return name, {"status": "up", "detail": resp.json()}
            return name, {"status": "degraded", "http_status": resp.status_code}
    except Exception as exc:
        return name, {"status": "down", "error": str(exc)}


@app.get("/health")
async def aggregated_health():
    """Verifica en paralelo la salud de todos los microservicios detrás del Gateway."""
    results = await asyncio.gather(
        check_downstream("support-service", SUPPORT_SERVICE_URL),
        check_downstream("report-service", REPORT_SERVICE_URL),
    )
    services = dict(results)
    all_up = all(info["status"] == "up" for info in services.values())
    return {
        "service": "api-gateway",
        "status": "healthy" if all_up else "degraded",
        "services": services,
    }


async def proxy_request(request: Request, base_url: str, target_path: str, service_name: str):
    """Reenvía la petición HTTP al microservicio destino aislando fallos de red."""
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    url = f"{base_url}{target_path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    body = await request.body()
    headers = {"X-Request-ID": request_id}
    if "content-type" in request.headers:
        headers["Content-Type"] = request.headers["content-type"]

    logger.info("%s %s -> %s (req_id=%s)", request.method, request.url.path, service_name, request_id)

    try:
        async with httpx.AsyncClient(timeout=GATEWAY_TIMEOUT) as client:
            upstream = await client.request(
                method=request.method,
                url=url,
                content=body,
                headers=headers,
            )
    except httpx.TimeoutException:
        logger.error("Timeout llamando a %s (req_id=%s)", service_name, request_id)
        return JSONResponse(
            status_code=504,
            content={
                "error": "Gateway Timeout",
                "service": service_name,
                "detail": f"{service_name} no respondió dentro de {GATEWAY_TIMEOUT}s.",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )
    except httpx.RequestError as exc:
        logger.error("Servicio no disponible: %s (%s) (req_id=%s)", service_name, exc, request_id)
        return JSONResponse(
            status_code=503,
            content={
                "error": "Service Unavailable",
                "service": service_name,
                "detail": f"El microservicio {service_name} no está disponible en este momento.",
                "request_id": request_id,
            },
            headers={"X-Request-ID": request_id},
        )

    resp_headers = {"X-Request-ID": request_id}
    if upstream.status_code == 204:
        return Response(status_code=204, headers=resp_headers)

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
        headers=resp_headers,
    )


# --- Rutas hacia Support Service ---
@app.api_route("/api/tickets", methods=["GET", "POST"])
async def proxy_tickets_root(request: Request):
    return await proxy_request(request, SUPPORT_SERVICE_URL, "/tickets", "support-service")


@app.api_route("/api/tickets/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def proxy_tickets_subpath(path: str, request: Request):
    return await proxy_request(request, SUPPORT_SERVICE_URL, f"/tickets/{path}", "support-service")


# --- Rutas hacia Report Service ---
@app.api_route("/api/reports", methods=["GET", "POST"])
async def proxy_reports_root(request: Request):
    return await proxy_request(request, REPORT_SERVICE_URL, "/reports", "report-service")


@app.api_route("/api/reports/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def proxy_reports_subpath(path: str, request: Request):
    return await proxy_request(request, REPORT_SERVICE_URL, f"/reports/{path}", "report-service")
