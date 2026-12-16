from typing import Any


class ServiceError(Exception):
    """Business-rule failure surfaced as RFC 7807 problem+json with a stable machine `code`."""

    def __init__(self, code: str, message: str, status: int = 422, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
