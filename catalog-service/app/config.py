import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    service_name: str = "catalog-service"
    log_level: str = "INFO"
    jwt_secret: str = field(default="", repr=False)
    jwt_algorithm: str = "HS256"
    internal_api_key: str = field(default="", repr=False)
    internal_gateway_url: str = ""
    tls_ca_file: str | None = None
    read_database_url: str | None = field(default=None, repr=False)
    redis_url: str | None = field(default=None, repr=False)
    rabbitmq_url: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ["CATALOG_DATABASE_URL"],
            service_name=os.getenv("SERVICE_NAME", "catalog-service"),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            jwt_secret=os.getenv("JWT_SECRET", ""),
            jwt_algorithm=os.getenv("JWT_ALGORITHM", "HS256"),
            internal_api_key=os.getenv("INTERNAL_API_KEY", ""),
            internal_gateway_url=os.getenv("INTERNAL_GATEWAY_URL", ""),
            tls_ca_file=os.getenv("TLS_CA_FILE") or None,
            read_database_url=os.getenv("CATALOG_READ_DATABASE_URL") or None,
            redis_url=os.getenv("REDIS_URL") or None,
            rabbitmq_url=os.getenv("RABBITMQ_URL") or None,
        )
