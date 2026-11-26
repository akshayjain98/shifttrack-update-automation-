class ConflictError(Exception):
    """Request is not allowed in the current state (maps to HTTP 409)."""
