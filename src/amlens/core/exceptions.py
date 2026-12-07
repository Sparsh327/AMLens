"""Custom exception hierarchy. Raise these instead of bare Exception."""


class AMLensError(Exception):
    """Base class for all AMLens errors."""


class ConfigError(AMLensError):
    """Missing or invalid configuration."""


class DatabaseUnavailableError(AMLensError):
    """A database could not be reached."""


class IngestionError(AMLensError):
    """Source data is malformed or doesn't match what the loader expects."""


class MonitoringError(AMLensError):
    """The rules engine got input it can't evaluate (missing columns, bad date range)."""


class ScoringError(AMLensError):
    """The risk scorer got input it can't use (missing columns, features in the wrong order)."""
