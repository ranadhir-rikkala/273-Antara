from prometheus_client import Counter, Gauge

REJECTED = Counter("antara_api_rejected_total", "Requests rejected with HTTP 429", ["reason"])
QUEUE_BACKLOG = Gauge("antara_queue_backlog", "Last observed activity backlog per task queue", ["queue"])
DOCUMENTS_PROCESSING = Gauge("antara_documents_processing", "Document versions still being processed")


class PrometheusAdmissionMetrics:
    def rejected(self, reason: str) -> None:
        REJECTED.labels(reason).inc()

    def backlog(self, queue: str, value: int) -> None:
        QUEUE_BACKLOG.labels(queue).set(value)


class PrometheusLoadGauges:
    def backlog(self, queue: str, value: int) -> None:
        QUEUE_BACKLOG.labels(queue).set(value)

    def documents_processing(self, value: int) -> None:
        DOCUMENTS_PROCESSING.set(value)
