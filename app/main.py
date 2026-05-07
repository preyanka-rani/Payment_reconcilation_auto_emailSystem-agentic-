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


APP_PREFIX = "/payment_reconciliation"


def create_inner_app() -> FastAPI:
    """
    Create and configure the inner FastAPI application (all routes live here).

    Returns:
        FastAPI app instance with all routes and middleware attached.
    """

    inner = FastAPI(
        title="Payment Reconciliation & Email Automation",
        description="Automated email-based payment reconciliation system for Mutation Land Portal (mutation.land.gov.bd). Handles bKash, Nagad, Upay, and Ekpay complaint emails, reconciles transactions against pg_service and divisional databases, and sends mirrored reply emails with reconciliation feedback.",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        contact={
            "name": "Mutation Land Portal",
            "url": "https://mutation.land.gov.bd/",
        },
    )

    # CORS Middleware
    inner.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include routes
    inner.include_router(router)

    # Startup event
    @inner.on_event("startup")
    def startup():
        logger.info("=== Starting Payment Reconciliation System ===")
        logger.info(f"Environment: {settings.ENVIRONMENT}")
        logger.info(f"API running on {settings.API_HOST}:{settings.API_PORT}")
        logger.info(f"Prefix: {APP_PREFIX}")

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
    @inner.on_event("shutdown")
    def shutdown():
        logger.info("=== Shutting down system ===")

    # Root endpoint
    @inner.get("/", tags=["health"])
    def root():
        return {
            "service": "Payment Reconciliation & Email Automation",
            "version": "1.0.0",
            "status": "running",
            "prefix": APP_PREFIX,
            "docs": f"{APP_PREFIX}/docs",
        }

    return inner


def create_app() -> FastAPI:
    """
    Create the outer FastAPI wrapper and mount the inner app at APP_PREFIX.

    Uvicorn serves this outer app. All routes are accessible under
    /payment_reconciliation/...

    Returns:
        Outer FastAPI app with inner app mounted at /payment_reconciliation.
    """
    outer = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    inner = create_inner_app()
    outer.mount(APP_PREFIX, inner)

    return outer


# Create app instance
app = create_app()
