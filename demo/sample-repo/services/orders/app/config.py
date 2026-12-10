import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://localhost/orders")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-secret")
    token_ttl_seconds: int = int(os.getenv("TOKEN_TTL", "3600"))
    payment_provider_url: str = os.getenv("PAYMENTS_URL", "https://payments.example/v1")
    smtp_host: str = os.getenv("SMTP_HOST", "localhost")


def load_settings() -> Settings:
    """Read configuration from the environment once at startup."""
    return Settings()
