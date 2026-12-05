"""No production wakeup until the installed native executor has a proven empty tool set."""


def wakeup_available():
    # Codex 0.174.0 still advertises execution and communication tools through
    # Responses AdditionalTools under the tested readOnly/never configuration.
    # This is deliberately not an environment flag or an operator override.
    return False


def require_wakeup_available():
    if not wakeup_available():
        raise ValueError("House alert wakeup requires a verified tool-free native executor")
