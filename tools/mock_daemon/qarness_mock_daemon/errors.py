class MockDaemonError(Exception):
    """An expected mock daemon failure with a safe message."""


class ProfileLockedError(MockDaemonError):
    """Another process already holds the profile lock."""


class RefusedError(MockDaemonError):
    """The controller refused the daemon for good, with the contract code that says why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
