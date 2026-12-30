from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./release_platform.db"
    kubeconfig_path: str = "/home/devops/.kube/config"
    k8s_context: str = "kind-ops-lab"

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )
    rollout_timeout_seconds: int = 120
    rollout_poll_interval_seconds: float = 2.0


settings = Settings()
