class MockDaemonError(Exception):
    # Only use messages safe for both the terminal and the background log.
    pass


class ProfileLockedError(MockDaemonError):
    pass


class RefusedError(MockDaemonError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
