"""Support the ordinary native executor; explicit policy still controls activation."""


def wakeup_available():
    return True


def require_wakeup_available():
    if not wakeup_available():
        raise ValueError("House alert wakeup is unavailable in this release")
