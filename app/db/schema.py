"""
Database initialization and schema setup
"""

# SQL schema for all tables

CREATE_PAYMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS payments (
    id INT PRIMARY KEY AUTO_INCREMENT,
    pay_unique_id VARCHAR(255) UNIQUE NOT NULL,
    transaction_id VARCHAR(255) UNIQUE NOT NULL,
    amount DECIMAL(12, 2) NOT NULL,
    currency VARCHAR(3) DEFAULT 'INR',
    client_id INT NOT NULL,
    payment_date DATETIME NOT NULL,
    payment_method VARCHAR(50),
    status ENUM('PENDING', 'SUCCESSFUL', 'FAILED', 'DUPLICATE') DEFAULT 'PENDING',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_pay_unique_id (pay_unique_id),
    INDEX idx_transaction_id (transaction_id),
    INDEX idx_client_id (client_id),
    INDEX idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CREATE_CHALLANS_TABLE = """
CREATE TABLE IF NOT EXISTS challans (
    id INT PRIMARY KEY AUTO_INCREMENT,
    challan_number VARCHAR(255) UNIQUE NOT NULL,
    transaction_id VARCHAR(255),
    amount DECIMAL(12, 2) NOT NULL,
    client_id INT NOT NULL,
    division_id INT,
    due_date DATE,
    issued_date DATE NOT NULL,
    status ENUM('PENDING', 'PAID', 'CANCELLED', 'OVERDUE') DEFAULT 'PENDING',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_challan_number (challan_number),
    INDEX idx_transaction_id (transaction_id),
    INDEX idx_client_id (client_id),
    INDEX idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CREATE_CLIENT_HISTORY_TABLE = """
CREATE TABLE IF NOT EXISTS client_history (
    id INT PRIMARY KEY AUTO_INCREMENT,
    client_id INT NOT NULL,
    transaction_id VARCHAR(255),
    pay_unique_id VARCHAR(255),
    action VARCHAR(100),
    amount DECIMAL(12, 2),
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_client_id (client_id),
    INDEX idx_transaction_id (transaction_id),
    FOREIGN KEY (client_id) REFERENCES challans(client_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CREATE_DIVISION_STATUS_TABLE = """
CREATE TABLE IF NOT EXISTS division_status (
    id INT PRIMARY KEY AUTO_INCREMENT,
    division_id INT NOT NULL,
    division_name VARCHAR(255) NOT NULL,
    status ENUM('ACTIVE', 'INACTIVE', 'SUSPENDED') DEFAULT 'ACTIVE',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY unique_division_id (division_id),
    INDEX idx_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CREATE_RECONCILIATION_LOGS_TABLE = """
CREATE TABLE IF NOT EXISTS reconciliation_logs (
    id INT PRIMARY KEY AUTO_INCREMENT,
    email_from VARCHAR(255) NOT NULL,
    email_subject VARCHAR(500),
    parsed_data JSON,
    validation_status VARCHAR(50),
    reconciliation_result JSON,
    decision VARCHAR(50),
    decision_reason TEXT,
    feedback_sent BOOLEAN DEFAULT FALSE,
    feedback_sent_at TIMESTAMP NULL,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_email_from (email_from),
    INDEX idx_decision (decision),
    INDEX idx_created_at (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

CREATE_ATTACHMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS attachments (
    id INT PRIMARY KEY AUTO_INCREMENT,
    reconciliation_log_id INT NOT NULL,
    filename VARCHAR(255),
    file_path TEXT,
    file_size BIGINT,
    mime_type VARCHAR(100),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_log_id (reconciliation_log_id),
    FOREIGN KEY (reconciliation_log_id) REFERENCES reconciliation_logs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


# SQLite-compatible schema
CREATE_PAYMENTS_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pay_unique_id TEXT UNIQUE NOT NULL,
    transaction_id TEXT UNIQUE NOT NULL,
    amount REAL NOT NULL,
    currency TEXT DEFAULT 'INR',
    client_id INTEGER NOT NULL,
    payment_date TEXT NOT NULL,
    payment_method TEXT,
    status TEXT DEFAULT 'PENDING',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_CHALLANS_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS challans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    challan_number TEXT UNIQUE NOT NULL,
    transaction_id TEXT,
    amount REAL NOT NULL,
    client_id INTEGER NOT NULL,
    division_id INTEGER,
    due_date TEXT,
    issued_date TEXT NOT NULL,
    status TEXT DEFAULT 'PENDING',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_CLIENT_HISTORY_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS client_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL,
    transaction_id TEXT,
    pay_unique_id TEXT,
    action TEXT,
    amount REAL,
    notes TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_DIVISION_STATUS_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS division_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    division_id INTEGER NOT NULL UNIQUE,
    division_name TEXT NOT NULL,
    status TEXT DEFAULT 'ACTIVE',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_RECONCILIATION_LOGS_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS reconciliation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email_from TEXT NOT NULL,
    email_subject TEXT,
    parsed_data TEXT,
    validation_status TEXT,
    reconciliation_result TEXT,
    decision TEXT,
    decision_reason TEXT,
    feedback_sent INTEGER DEFAULT 0,
    feedback_sent_at TEXT,
    error_message TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

CREATE_ATTACHMENTS_TABLE_SQLITE = """
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reconciliation_log_id INTEGER NOT NULL,
    filename TEXT,
    file_path TEXT,
    file_size INTEGER,
    mime_type TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (reconciliation_log_id) REFERENCES reconciliation_logs(id) ON DELETE CASCADE
);
"""


def get_schema_statements(engine: str):
    """Return ordered CREATE TABLE statements for selected DB engine."""
    if engine.lower() == "sqlite":
        return [
            ("payments", CREATE_PAYMENTS_TABLE_SQLITE),
            ("challans", CREATE_CHALLANS_TABLE_SQLITE),
            ("client_history", CREATE_CLIENT_HISTORY_TABLE_SQLITE),
            ("division_status", CREATE_DIVISION_STATUS_TABLE_SQLITE),
            ("reconciliation_logs", CREATE_RECONCILIATION_LOGS_TABLE_SQLITE),
            ("attachments", CREATE_ATTACHMENTS_TABLE_SQLITE),
        ]

    return [
        ("payments", CREATE_PAYMENTS_TABLE),
        ("challans", CREATE_CHALLANS_TABLE),
        ("client_history", CREATE_CLIENT_HISTORY_TABLE),
        ("division_status", CREATE_DIVISION_STATUS_TABLE),
        ("reconciliation_logs", CREATE_RECONCILIATION_LOGS_TABLE),
        ("attachments", CREATE_ATTACHMENTS_TABLE),
    ]
