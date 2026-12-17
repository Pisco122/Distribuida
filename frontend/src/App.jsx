import React, { useEffect, useState, useCallback, useRef } from "react";

const API_URL =
import.meta.env.VITE_API_URL || `http://${window.location.hostname}:8000`;

const REPORT_TYPES = [
    { value: "FULL_METRICS", label: "Métricas Completas (FULL_METRICS)" },
    { value: "SUMMARY_BY_STATUS", label: "Resumen por Estado (SUMMARY_BY_STATUS)" },
    { value: "SUMMARY_BY_PRIORITY", label: "Resumen por Prioridad (SUMMARY_BY_PRIORITY)" },
    { value: "SUMMARY_BY_CATEGORY", label: "Resumen por Categoría (SUMMARY_BY_CATEGORY)" },
    { value: "SLA_AGING", label: "Antigüedad / SLA (SLA_AGING)" },
];

const PRIO_BADGE = {
    LOW: "text-bg-secondary",
    MEDIUM: "text-bg-primary",
    HIGH: "text-bg-warning",
    CRITICAL: "text-bg-danger",
};

const STATUS_BADGE = {
    PENDING: "text-bg-secondary",
    PROCESSING: "text-bg-info",
    COMPLETED: "text-bg-success",
    FAILED: "text-bg-danger",
};

function getWorkerBadgeClass(workerId) {
    if (!workerId) return "text-bg-secondary";
    if (workerId.includes("1")) return "text-bg-primary";
    if (workerId.includes("2")) return "text-bg-success";
    return "text-bg-warning";
}

function formatTime(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr.endsWith("Z") ? isoStr : `${isoStr}Z`);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export default function App() {
    const [tab, setTab] = useState("tickets");
    const [health, setHealth] = useState(null);
    const [lastRequestId, setLastRequestId] = useState("—");

    // --- Estado Tickets ---
    const [tickets, setTickets] = useState([]);
    const [totalTickets, setTotalTickets] = useState(0);
    const [filterStatus, setFilterStatus] = useState("");
    const [filterPriority, setFilterPriority] = useState("");
    const [ticketError, setTicketError] = useState("");
    const [ticketNotice, setTicketNotice] = useState("");
    const [seeding, setSeeding] = useState(false);

    const [form, setForm] = useState({
        title: "",
        description: "",
        category: "SOFTWARE",
        priority: "MEDIUM",
        requester: "",
    });

    // --- Estado Reportes y Benchmark ---
    const [reports, setReports] = useState([]);
    const [reportError, setReportError] = useState("");
    const [reportType, setReportType] = useState("FULL_METRICS");
    const [delaySeconds, setDelaySeconds] = useState(2);
    const [simulateError, setSimulateError] = useState(false);
    const [selectedReport, setSelectedReport] = useState(null);
    const [submittingReport, setSubmittingReport] = useState(false);

    const [benchmarkResult, setBenchmarkResult] = useState(null);
    const benchmarkRef = useRef({ ids: [], startTime: 0, running: false });

    const apiFetch = useCallback(async (path, options = {}) => {
        const res = await fetch(`${API_URL}${path}`, {
            headers: { "Content-Type": "application/json", ...(options.headers || {}) },
                                ...options,
        });
        const reqId = res.headers.get("X-Request-ID");
        if (reqId) setLastRequestId(reqId);

        if (res.status === 204) return null;
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            const msg = data.detail || data.error || `Error HTTP ${res.status}`;
            throw new Error(`[HTTP ${res.status}] ${msg}`);
        }
        return data;
    }, []);

    const loadHealth = useCallback(async () => {
        try {
            const res = await fetch(`${API_URL}/health`);
            setHealth(await res.json());
        } catch {
            setHealth({ status: "down", services: {} });
        }
    }, []);

    const loadTickets = useCallback(async () => {
        try {
            setTicketError("");
            const params = new URLSearchParams({ limit: "50" });
            if (filterStatus) params.set("status", filterStatus);
            if (filterPriority) params.set("priority", filterPriority);
            const data = await apiFetch(`/api/tickets?${params.toString()}`);
            setTickets(data.items || []);
            setTotalTickets(data.total || 0);
        } catch (err) {
            setTicketError(err.message);
        }
    }, [apiFetch, filterStatus, filterPriority]);

    const loadReports = useCallback(async () => {
        try {
            setReportError("");
            const data = await apiFetch("/api/reports?limit=50");
            const items = data.items || [];
            setReports(items);

            // Verificar si un benchmark de 10 tareas ya terminó
            if (benchmarkRef.current.running) {
                const tracked = items.filter((r) => benchmarkRef.current.ids.includes(r.id));
                const allDone =
                tracked.length === benchmarkRef.current.ids.length &&
                tracked.every((r) => r.status === "COMPLETED" || r.status === "FAILED");

                if (allDone) {
                    const totalSec = ((performance.now() - benchmarkRef.current.startTime) / 1000).toFixed(2);
                    const counts = {};
                    tracked.forEach((r) => {
                        const w = r.processed_by || "desconocido";
                        counts[w] = (counts[w] || 0) + 1;
                    });
                    benchmarkRef.current.running = false;
                    setBenchmarkResult({ totalSec, totalTasks: tracked.length, counts });
                }
            }
        } catch (err) {
            setReportError(err.message);
        }
    }, [apiFetch]);

    useEffect(() => {
        loadHealth();
        const id = setInterval(loadHealth, 5000);
        return () => clearInterval(id);
    }, [loadHealth]);

    useEffect(() => {
        loadTickets();
    }, [loadTickets]);

    useEffect(() => {
        loadReports();
    }, [loadReports]);

    useEffect(() => {
        const hasActive =
        benchmarkRef.current.running ||
        reports.some((r) => r.status === "PENDING" || r.status === "PROCESSING");
        if (!hasActive) return;
        const id = setInterval(loadReports, 1000);
        return () => clearInterval(id);
    }, [reports, loadReports]);

    // --- Handlers Tickets ---
    async function handleCreateTicket(e) {
        e.preventDefault();
        try {
            setTicketError("");
            await apiFetch("/api/tickets", { method: "POST", body: JSON.stringify(form) });
            setForm({ title: "", description: "", category: "SOFTWARE", priority: "MEDIUM", requester: "" });
            setTicketNotice("Ticket registrado correctamente en db_negocio (VM1).");
            setTimeout(() => setTicketNotice(""), 3500);
            loadTickets();
        } catch (err) {
            setTicketError(err.message);
        }
    }

    async function handleStatusChange(ticketId, newStatus) {
        try {
            setTicketError("");
            await apiFetch(`/api/tickets/${ticketId}`, {
                method: "PATCH",
                body: JSON.stringify({ status: newStatus }),
            });
            loadTickets();
        } catch (err) {
            setTicketError(err.message);
        }
    }

    async function handleDeleteTicket(ticketId) {
        try {
            setTicketError("");
            await apiFetch(`/api/tickets/${ticketId}`, { method: "DELETE" });
            loadTickets();
        } catch (err) {
            setTicketError(err.message);
        }
    }

    async function handleSeedTickets() {
        setSeeding(true);
        setTicketError("");
        try {
            const res = await apiFetch("/api/tickets/seed?count=500", { method: "POST" });
            setTicketNotice(res.message);
            setTimeout(() => setTicketNotice(""), 4000);
            loadTickets();
        } catch (err) {
            setTicketError(err.message);
        } finally {
            setSeeding(false);
        }
    }

    // --- Handlers Reportes ---
    async function handleRequestReport(e) {
        e.preventDefault();
        setSubmittingReport(true);
        setReportError("");
        try {
            await apiFetch("/api/reports", {
                method: "POST",
                body: JSON.stringify({
                    report_type: reportType,
                    delay_seconds: Number(delaySeconds),
                                     simulate_error: simulateError,
                }),
            });
            await loadReports();
        } catch (err) {
            setReportError(err.message);
        } finally {
            setSubmittingReport(false);
        }
    }

    async function handleBenchmark10() {
        setSubmittingReport(true);
        setReportError("");
        setBenchmarkResult(null);

        const types = [
            "FULL_METRICS",
            "SUMMARY_BY_STATUS",
            "SUMMARY_BY_PRIORITY",
            "SUMMARY_BY_CATEGORY",
            "SLA_AGING",
            "FULL_METRICS",
            "SUMMARY_BY_STATUS",
            "SUMMARY_BY_PRIORITY",
            "SUMMARY_BY_CATEGORY",
            "SLA_AGING",
        ];

        try {
            const startTime = performance.now();
            const created = await Promise.all(
                types.map((t) =>
                apiFetch("/api/reports", {
                    method: "POST",
                    body: JSON.stringify({
                        report_type: t,
                        delay_seconds: Number(delaySeconds),
                                         simulate_error: false,
                    }),
                })
                )
            );
            benchmarkRef.current = {
                ids: created.map((c) => c.id),
                startTime,
                running: true,
            };
            await loadReports();
        } catch (err) {
            setReportError(err.message);
        } finally {
            setSubmittingReport(false);
        }
    }

    const supportStatus = health?.services?.["support-service"]?.status || "down";
    const reportStatus = health?.services?.["report-service"]?.status || "down";
    const gatewayStatus =
    health?.status === "healthy" ? "up" : health?.status === "degraded" ? "degraded" : "down";

    const statusColor = (st) =>
    st === "up" ? "bg-success" : st === "degraded" ? "bg-warning text-dark" : "bg-danger";

    return (
        <div className="container py-4">
        {/* Header */}
        <div className="d-flex flex-wrap justify-content-between align-items-center pb-3 mb-4 border-bottom gap-3">
        <div>
        <h1 className="h3 mb-1 fw-bold">HelpDesk Distribuido</h1>
        <small className="text-secondary">
        VM1 (Frontend · Gateway · Support · PostgreSQL) ↔ VM2 (Report · RabbitMQ · Worker 1 &amp; 2)
        </small>
        </div>
        <div className="d-flex gap-2 flex-wrap">
        <span className={`badge rounded-pill px-3 py-2 ${statusColor(gatewayStatus)}`}>
        Gateway: {gatewayStatus.toUpperCase()}
        </span>
        <span className={`badge rounded-pill px-3 py-2 ${statusColor(supportStatus)}`}>
        Support (VM1): {supportStatus.toUpperCase()}
        </span>
        <span className={`badge rounded-pill px-3 py-2 ${statusColor(reportStatus)}`}>
        Report (VM2): {reportStatus.toUpperCase()}
        </span>
        </div>
        </div>

        {/* Tabs & Traceability */}
        <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-4">
        <ul className="nav nav-pills">
        <li className="nav-item">
        <button
        className={`nav-link ${tab === "tickets" ? "active" : ""}`}
        onClick={() => setTab("tickets")}
        >
        Tickets ({totalTickets})
        </button>
        </li>
        <li className="nav-item">
        <button
        className={`nav-link ${tab === "reports" ? "active" : ""}`}
        onClick={() => setTab("reports")}
        >
        Reportes Asíncronos ({reports.length})
        </button>
        </li>
        </ul>
        <span className="badge text-bg-dark border font-monospace py-2 px-3">
        X-Request-ID: {lastRequestId}
        </span>
        </div>

        {/* VISTA 1: TICKETS */}
        {tab === "tickets" && (
            <div className="row g-4">
            <div className="col-lg-4">
            <div className="card shadow-sm">
            <div className="card-body">
            <h2 className="h5 card-title mb-3">Nuevo Ticket (Síncrono)</h2>
            <form onSubmit={handleCreateTicket}>
            <div className="mb-3">
            <label className="form-label small text-secondary">Título</label>
            <input
            className="form-control"
            required
            minLength={3}
            placeholder="Ej. Fallo en impresora de caja"
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
            />
            </div>
            <div className="mb-3">
            <label className="form-label small text-secondary">Descripción</label>
            <textarea
            className="form-control"
            required
            rows={3}
            minLength={3}
            placeholder="Detalle del incidente..."
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
            </div>
            <div className="row g-2 mb-3">
            <div className="col-6">
            <label className="form-label small text-secondary">Categoría</label>
            <select
            className="form-select"
            value={form.category}
            onChange={(e) => setForm({ ...form, category: e.target.value })}
            >
            <option value="SOFTWARE">SOFTWARE</option>
            <option value="HARDWARE">HARDWARE</option>
            <option value="REDES">REDES</option>
            <option value="ACCESOS">ACCESOS</option>
            <option value="GENERAL">GENERAL</option>
            </select>
            </div>
            <div className="col-6">
            <label className="form-label small text-secondary">Prioridad</label>
            <select
            className="form-select"
            value={form.priority}
            onChange={(e) => setForm({ ...form, priority: e.target.value })}
            >
            <option value="LOW">LOW</option>
            <option value="MEDIUM">MEDIUM</option>
            <option value="HIGH">HIGH</option>
            <option value="CRITICAL">CRITICAL</option>
            </select>
            </div>
            </div>
            <div className="mb-3">
            <label className="form-label small text-secondary">Solicitante</label>
            <input
            className="form-control"
            required
            minLength={3}
            placeholder="usuario@empresa.com"
            value={form.requester}
            onChange={(e) => setForm({ ...form, requester: e.target.value })}
            />
            </div>
            <button className="btn btn-primary w-100" type="submit">
            Crear Ticket
            </button>
            </form>

            <hr />
            <button
            className="btn btn-outline-secondary w-100"
            onClick={handleSeedTickets}
            disabled={seeding}
            >
            {seeding ? "Generando..." : "+ Generar 500 Tickets de Prueba"}
            </button>
            </div>
            </div>
            </div>

            <div className="col-lg-8">
            <div className="card shadow-sm">
            <div className="card-body">
            <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <h2 className="h5 mb-0">Lista de Tickets</h2>
            <div className="d-flex gap-2 flex-wrap">
            <select
            className="form-select form-select-sm w-auto"
            value={filterStatus}
            onChange={(e) => setFilterStatus(e.target.value)}
            >
            <option value="">Todos los estados</option>
            <option value="OPEN">OPEN</option>
            <option value="IN_PROGRESS">IN_PROGRESS</option>
            <option value="RESOLVED">RESOLVED</option>
            <option value="CLOSED">CLOSED</option>
            </select>
            <select
            className="form-select form-select-sm w-auto"
            value={filterPriority}
            onChange={(e) => setFilterPriority(e.target.value)}
            >
            <option value="">Todas las prioridades</option>
            <option value="LOW">LOW</option>
            <option value="MEDIUM">MEDIUM</option>
            <option value="HIGH">HIGH</option>
            <option value="CRITICAL">CRITICAL</option>
            </select>
            <button className="btn btn-sm btn-outline-light" onClick={loadTickets}>
            Recargar
            </button>
            </div>
            </div>

            {ticketError && <div className="alert alert-danger py-2">{ticketError}</div>}
            {ticketNotice && <div className="alert alert-info py-2">{ticketNotice}</div>}

            <div className="table-responsive">
            <table className="table table-hover align-middle mb-0">
            <thead>
            <tr>
            <th>ID</th>
            <th>Título</th>
            <th>Categoría</th>
            <th>Prioridad</th>
            <th>Estado</th>
            <th>Acción</th>
            </tr>
            </thead>
            <tbody>
            {tickets.map((t) => (
                <tr key={t.id}>
                <td>#{t.id}</td>
                <td>
                <div className="fw-semibold">{t.title}</div>
                <small className="text-secondary">{t.requester}</small>
                </td>
                <td>{t.category}</td>
                <td>
                <span className={`badge ${PRIO_BADGE[t.priority] || "text-bg-secondary"}`}>
                {t.priority}
                </span>
                </td>
                <td>
                <select
                className="form-select form-select-sm w-auto"
                value={t.status}
                onChange={(e) => handleStatusChange(t.id, e.target.value)}
                >
                <option value="OPEN">OPEN</option>
                <option value="IN_PROGRESS">IN_PROGRESS</option>
                <option value="RESOLVED">RESOLVED</option>
                <option value="CLOSED">CLOSED</option>
                </select>
                </td>
                <td>
                <button
                className="btn btn-sm btn-outline-danger"
                onClick={() => handleDeleteTicket(t.id)}
                >
                Eliminar
                </button>
                </td>
                </tr>
            ))}
            {tickets.length === 0 && (
                <tr>
                <td colSpan={6} className="text-center text-secondary py-4">
                No hay tickets para mostrar.
                </td>
                </tr>
            )}
            </tbody>
            </table>
            </div>
            </div>
            </div>
            </div>
            </div>
        )}

        {/* VISTA 2: REPORTES ASÍNCRONOS */}
        {tab === "reports" && (
            <div className="row g-4">
            <div className="col-lg-4">
            <div className="card shadow-sm">
            <div className="card-body">
            <h2 className="h5 card-title mb-3">Solicitar Reporte (RabbitMQ)</h2>
            <form onSubmit={handleRequestReport}>
            <div className="mb-3">
            <label className="form-label small text-secondary">Tipo de reporte</label>
            <select
            className="form-select"
            value={reportType}
            onChange={(e) => setReportType(e.target.value)}
            >
            {REPORT_TYPES.map((rt) => (
                <option key={rt.value} value={rt.value}>
                {rt.label}
                </option>
            ))}
            </select>
            </div>
            <div className="mb-3">
            <label className="form-label small text-secondary">
            Carga simulada por tarea: <strong>{delaySeconds}s</strong>
            </label>
            <input
            type="range"
            className="form-range"
            min="0"
            max="10"
            value={delaySeconds}
            onChange={(e) => setDelaySeconds(e.target.value)}
            />
            </div>
            <div className="form-check mb-3">
            <input
            id="simErr"
            className="form-check-input"
            type="checkbox"
            checked={simulateError}
            onChange={(e) => setSimulateError(e.target.checked)}
            />
            <label className="form-check-label small text-secondary" htmlFor="simErr">
            Simular fallo (probar desvío a DLQ)
            </label>
            </div>

            <button className="btn btn-primary w-100 mb-2" type="submit" disabled={submittingReport}>
            Solicitar 1 Reporte (202 Accepted)
            </button>
            <button
            className="btn btn-warning w-100 fw-semibold"
            type="button"
            onClick={handleBenchmark10}
            disabled={submittingReport}
            >
            Lanzar Benchmark (10 Tareas)
            </button>
            </form>

            {benchmarkRef.current.running && (
                <div className="alert alert-info mt-3 mb-0 py-2 small">
                Midiendo lote de 10 tareas en tiempo real...
                </div>
            )}

            {benchmarkResult && (
                <div className="alert alert-success mt-3 mb-0 small">
                <div className="fw-bold mb-1">
                Benchmark completado ({benchmarkResult.totalTasks} tareas)
                </div>
                <div>
                Tiempo total: <strong>{benchmarkResult.totalSec} segundos</strong>
                </div>
                <div className="mt-1">
                Distribución:{" "}
                {Object.entries(benchmarkResult.counts)
                    .map(([w, c]) => `${w}: ${c}`)
                    .join(" · ")}
                    </div>
                    </div>
            )}
            </div>
            </div>
            </div>

            <div className="col-lg-8">
            <div className="card shadow-sm">
            <div className="card-body">
            <div className="d-flex justify-content-between align-items-center mb-3">
            <h2 className="h5 mb-0">Historial y Trazabilidad de Workers</h2>
            <button className="btn btn-sm btn-outline-light" onClick={loadReports}>
            Actualizar
            </button>
            </div>

            {reportError && <div className="alert alert-danger py-2">{reportError}</div>}

            <div className="table-responsive">
            <table className="table table-hover align-middle mb-0 small">
            <thead>
            <tr>
            <th>ID</th>
            <th>Tipo</th>
            <th>Estado</th>
            <th>Worker</th>
            <th>Inicio</th>
            <th>Fin</th>
            <th>Duración</th>
            <th>Detalle</th>
            </tr>
            </thead>
            <tbody>
            {reports.map((r) => (
                <tr key={r.id}>
                <td className="font-monospace">{r.id.slice(0, 8)}</td>
                <td>{r.report_type}</td>
                <td>
                <span className={`badge ${STATUS_BADGE[r.status] || "text-bg-secondary"}`}>
                {r.status}
                </span>
                </td>
                <td>
                {r.processed_by ? (
                    <span className={`badge font-monospace ${getWorkerBadgeClass(r.processed_by)}`}>
                    {r.processed_by}
                    </span>
                ) : (
                    <span className="text-secondary">En cola...</span>
                )}
                </td>
                <td>{formatTime(r.started_at)}</td>
                <td>{formatTime(r.completed_at)}</td>
                <td>{r.processing_time_ms ? `${r.processing_time_ms} ms` : "—"}</td>
                <td>
                <button
                className="btn btn-sm btn-outline-info"
                onClick={() => setSelectedReport(r)}
                >
                JSON
                </button>
                </td>
                </tr>
            ))}
            {reports.length === 0 && (
                <tr>
                <td colSpan={8} className="text-center text-secondary py-4">
                Aún no se han solicitado reportes.
                </td>
                </tr>
            )}
            </tbody>
            </table>
            </div>

            {selectedReport && (
                <div className="mt-3 p-3 bg-black rounded border">
                <div className="d-flex justify-content-between align-items-center mb-2">
                <strong className="small">
                Resultado — {selectedReport.report_type} ({selectedReport.id.slice(0, 8)})
                </strong>
                <button
                className="btn btn-sm btn-outline-secondary"
                onClick={() => setSelectedReport(null)}
                >
                Cerrar
                </button>
                </div>
                <pre className="mb-0 text-info small" style={{ maxHeight: 280, overflow: "auto" }}>
                {JSON.stringify(
                    selectedReport.result || {
                        error_message: selectedReport.error_message,
                        status: selectedReport.status,
                    },
                    null,
                    2
                )}
                </pre>
                </div>
            )}
            </div>
            </div>
            </div>
            </div>
        )}
        </div>
    );
}
