class StaleRevisionError(Exception):
    """The caller's saved revision no longer matches the current revision."""
