class DomainError(Exception):
    """An error the API turns into a JSON response with this status code.

    Args:
        message: Shown to the user as `detail`.
        errors: Optional list of specific problems (e.g. one per bad CSV line),
            returned as `errors` next to `detail`.
    """

    status_code = 400

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.errors = errors


class NotFound(DomainError):
    status_code = 404


class Conflict(DomainError):
    """The request is valid but the workflow is not in a state that allows it."""

    status_code = 409


class Invalid(DomainError):
    status_code = 422
