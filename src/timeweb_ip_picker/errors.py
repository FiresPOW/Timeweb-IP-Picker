class PickerError(Exception):
    """Base error for picker failures."""


class ConfigError(PickerError):
    """Configuration is invalid."""


class ApiError(PickerError):
    """Remote API returned an unexpected result."""


class RateLimitError(ApiError):
    """API rate limit was exceeded."""


class HistoryWriteError(PickerError):
    """History file could not be written."""


class InsufficientBalanceError(ApiError):
    """Account balance is insufficient for the requested operation."""

    def __init__(self, message: str, required_balance: int | float | None = None) -> None:
        super().__init__(message)
        self.required_balance = required_balance


class InvalidAvailabilityZoneError(ApiError):
    """Availability zone is not valid for the requested operation."""

    def __init__(self, zone: str, message: str) -> None:
        super().__init__(message)
        self.zone = zone


class DailyLimitExceededError(ApiError):
    """Daily creation limit was exceeded."""

    def __init__(
        self,
        message: str,
        limit: int | None = None,
        available_date_for_creation: str | None = None,
    ) -> None:
        super().__init__(message)
        self.limit = limit
        self.available_date_for_creation = available_date_for_creation
