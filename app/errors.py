"""Application-specific error types."""


class AppError(Exception):
    """An expected application error that can be returned to an API client."""

    def __init__(self, code: str, message: str, next_step: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
