class AutomationError(Exception):
    """Base class for browser automation failures."""


class ConfigurationError(AutomationError):
    pass


class AuthenticationError(AutomationError):
    pass


class ManualInterventionRequired(AutomationError):
    """CAPTCHA / MFA / OTP or any other human verification. We never try to bypass it."""


class ElementNotFound(AutomationError):
    pass


class FormValidationError(AutomationError):
    pass


class DuplicateSubmissionError(AutomationError):
    pass


class TrackerNotRunning(FormValidationError):
    """The ShiftTrack tracker is not running, so there is no session to end."""


class MinimumTimeNotReached(AutomationError):
    """Less than the configured minimum work time is tracked; ending the session is postponed."""

    def __init__(self, message: str, minutes_remaining: int):
        super().__init__(message)
        self.minutes_remaining = minutes_remaining
