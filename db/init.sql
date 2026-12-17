CREATE DATABASE db_negocio;
CREATE DATABASE db_reportes;

-- ==========================================
-- BASE DE DATOS 1: Microservicio 1 (Negocio)
-- ==========================================
\connect db_negocio

CREATE TABLE IF NOT EXISTS tickets (
    id SERIAL PRIMARY KEY,
    title VARCHAR(150) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(50) NOT NULL DEFAULT 'GENERAL',
    priority VARCHAR(20) NOT NULL DEFAULT 'MEDIUM'
        CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    status VARCHAR(20) NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED', 'CLOSED')),
    requester VARCHAR(100) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_priority ON tickets(priority);

INSERT INTO tickets (title, description, category, priority, status, requester) VALUES
('Fallo en impresora de red', 'No responde el servidor de impresión en planta baja.', 'HARDWARE', 'HIGH', 'OPEN', 'juan.perez@empresa.com'),
('Acceso a VPN corporativa', 'Usuario nuevo requiere perfil FortiClient activo.', 'REDES', 'MEDIUM', 'IN_PROGRESS', 'maria.lopez@empresa.com'),
('Error 500 en módulo de ventas', 'Al cerrar caja el sistema arroja error interno.', 'SOFTWARE', 'CRITICAL', 'OPEN', 'caja04@empresa.com'),
('Cambio de teclado defectuoso', 'Tecla Enter atascada en estación de recepción.', 'HARDWARE', 'LOW', 'RESOLVED', 'recepcion@empresa.com');

-- ==========================================
-- BASE DE DATOS 2: Microservicio 2 (Reportes)
-- ==========================================
\connect db_reportes

CREATE TABLE IF NOT EXISTS reports (
    id UUID PRIMARY KEY,
    report_type VARCHAR(50) NOT NULL
        CHECK (report_type IN (
            'SUMMARY_BY_STATUS',
            'SUMMARY_BY_PRIORITY',
            'SUMMARY_BY_CATEGORY',
            'SLA_AGING',
            'FULL_METRICS'
        )),
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')),
    processed_by VARCHAR(100),
    processing_time_ms INTEGER,
    result JSONB,
    error_message TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_reports_status ON reports(status);
