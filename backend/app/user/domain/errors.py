class AccountEmailInUseError(Exception):
    """Another account already owns this normalized email."""


class AccountLockBusyError(Exception):
    """A requested account lock could not be acquired immediately."""


class LastAdminRequiredError(Exception):
    """At least one active human administrator must remain."""
