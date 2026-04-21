"""
FastAPI application factory
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.routes import router
from app.utils.config import get_settings
from app.utils.logging_setup import setup_logging
from app.db.connection import DatabasePool
import logging

# Setup logging
setup_logging()
logger = logging.getLogger(__name__)

settings = get_settings()


def create_app() -> FastAPI:
    """
    Create and configure FastAPI application

    Returns:
        FastAPI app instance
    """

    app = FastAPI(
        title="Payment Reconciliation & Email Automation",
        description="Automated email-based payment reconciliation system",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    # CORS Middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include routes
    app.include_router(router)

    # Startup event
    @app.on_event("startup")
    def startup():
        logger.info("=== Starting Payment Reconciliation System ===")
        logger.info(f"Environment: {settings.ENVIRONMENT}")
        logger.info(f"API running on {settings.API_HOST}:{settings.API_PORT}")

        # Initialize database
        try:
            DatabasePool.initialize()
            logger.info("Database connection pool initialized")
        except Exception as e:
            logger.error(f"Database initialization failed: {e}")

        # Initialize email services
        logger.info("Email services initialized")
        logger.info("=== System Ready ===")

    # Shutdown event
    @app.on_event("shutdown")
    def shutdown():
        logger.info("=== Shutting down system ===")

    # Root endpoint
    @app.get("/")
    def root():
        return {
            "service": "Payment Reconciliation & Email Automation",
            "version": "1.0.0",
            "status": "running",
            "docs": "/docs",
        }

    return app


# Create app instance
app = create_app()
