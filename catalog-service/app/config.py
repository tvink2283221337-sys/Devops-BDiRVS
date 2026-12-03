import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    service_name: str = "catalog-service"
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ["CATALOG_DATABASE_URL"],
            service_name=os.getenv("SERVICE_NAME", "catalog-service"),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
        )
