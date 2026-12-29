"""Fail-closed site restriction signal (not swallowed by ``except Exception``)."""


class SiteRestriction(BaseException):
    """Authentication, challenge or rate-limit restriction from X."""
