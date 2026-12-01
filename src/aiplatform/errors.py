"""The gateway's own errors. Each maps to one HTTP status and one stable error code."""

from __future__ import annotations


class GatewayError(Exception):
    """An error returned to the caller. ``message`` never contains provider text, keys or prompt content."""

    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def unauthenticated() -> GatewayError:
    # One body for every authentication failure, so a caller cannot probe which keys exist.
    return GatewayError(401, "unauthenticated", "Missing or unknown API key.")


def forbidden(code: str, message: str) -> GatewayError:
    return GatewayError(403, code, message)


def not_found(message: str) -> GatewayError:
    return GatewayError(404, "model_not_found", message)


def retired(message: str) -> GatewayError:
    return GatewayError(410, "model_retired", message)


def too_many(code: str, message: str, retry_after: int) -> GatewayError:
    return GatewayError(429, code, message, retry_after=max(1, retry_after))


def provider_failed(message: str) -> GatewayError:
    return GatewayError(502, "provider_error", message)


def unavailable(message: str, retry_after: int) -> GatewayError:
    return GatewayError(503, "no_provider_available", message, retry_after=max(1, retry_after))
