class MockDaemonError(Exception):
    """An expected mock daemon failure with a safe message."""


class ProfileLockedError(MockDaemonError):
    """Another process already holds the profile lock."""
