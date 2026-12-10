from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"

    database_url: str = "postgresql://antara:antara@localhost:5433/antara"

    s3_endpoint: str = "localhost:8333"
    s3_access_key: str = "antara"
    s3_secret_key: str = "antara-secret"
    s3_bucket: str = "documents"

    llm_base_url: str = "http://localhost:8088/v1"
    llm_model: str = "qwen2.5:7b-instruct"
    llm_temperature: float = 0.0
    llm_max_tokens: int = 512
    embedding_model: str = "nomic-embed-text"
    embedding_dim: int = 768
    embedding_base_url: str = ""

    llm_upstream_url: str = "http://localhost:11434/v1"
    embed_upstream_url: str = ""
    gateway_max_inflight_chat: int = 4
    gateway_max_inflight_embed: int = 8
    gateway_wait_seconds: float = 2.0

    worker_queue: str = "ingest-cpu"
    max_concurrent_activities: int = 8
    embed_batch_size: int = 32
    gpu_offload_backlog: int = 64

    max_inflight_requests: int = 64

    gateway_url: str = "http://gateway:8080"
    gateway_pods_url: str = "http://gateway-pods:8080"
    signoz_url: str = "http://signoz:8080/signoz"
    signoz_email: str = ""
    signoz_password: str = ""
    signoz_public_url: str = "/signoz"
    temporal_ui_url: str = "/temporal"
    model_catalog_url: str = ""
    pinned_model_digests: dict[str, str] = {}
    k8s_namespace: str = "antara"
    node_name: str = ""
    chaos_enabled: bool = False
    ops_target_url: str = "http://api:8000"
    reconcile_every_seconds: int = 120
    reconcile_stale_minutes: int = 5
    governance_every_seconds: int = 900
    governance_unused_days: int = 30
    governance_expiring_days: int = 3
    governance_explain_limit: int = 5
    governance_review_days: int = 14

    auth_mode: str = "headers"
    oidc_issuer: str = ""
    oidc_jwks_url: str = ""
    oidc_client_id: str = "antara-web"
    login_users: dict[str, dict[str, Any]] = {}
    session_secret: str = ""
    session_hours: int = 12
    service_token: str = ""
    alert_webhook_secret: str = ""
    # Service-desk agents tickets can be assigned to (people who sign in with service-desk are added).
    desk_agents: list[str] = ["sam"]

    service_name: str = "antara"
    environment_label: str = "local · k3s"
    deployment_name: str = ""
    peer_name: str = ""
    peer_url: str = ""
    cloud_project: str = ""
    otel_endpoint: str = ""
    temporal_metrics_port: int = 0

    incident_similarity: float = 0.82
    incident_window_minutes: int = 60
    access_read_seconds: int = 30 * 86400
    access_write_seconds: int = 7 * 86400
    lifecycle_overlap_seconds: int = 300
    lifecycle_principal_template: str = "persona-{user_id}@antara-273-gke.iam.gserviceaccount.com"
    scim_token: str = ""
    scim_group_roles: dict[str, str] = {}
    approval_step_sla_seconds: int = 120

    cache_similarity: float = 0.95
    cache_ttl_hours: int = 7 * 24
    cache_min_citation_score: float = 0.6
    answer_min_score: float = 0.6
    max_ingest_backlog: int = 500
    max_agent_backlog: int = 100
    max_documents_in_flight: int = 1000


settings = Settings()
