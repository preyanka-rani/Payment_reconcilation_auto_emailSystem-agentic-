"""
Database initialization script
Run this to set up all tables
"""

import sys
import logging
from app.db.connection import DatabasePool, get_db_connection
from app.db.schema import get_schema_statements
from app.utils.config import get_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
settings = get_settings()


def init_database():
    """Initialize all database tables"""

    try:
        # Initialize connection pool
        DatabasePool.initialize()
        logger.info("✓ Database pool initialized")

        # Create tables
        with get_db_connection() as conn:
            cursor = conn.cursor()

            tables = get_schema_statements(settings.DB_ENGINE)

            for table_name, create_statement in tables:
                try:
                    cursor.execute(create_statement)
                    logger.info(f"✓ Table '{table_name}' created/verified")
                except Exception as e:
                    logger.warning(f"⚠ Table '{table_name}': {e}")

        logger.info("✓ Database initialization complete!")
        return True

    except Exception as e:
        logger.error(f"✗ Database initialization failed: {e}")
        return False


if __name__ == "__main__":
    success = init_database()
    sys.exit(0 if success else 1)
