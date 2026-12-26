"""Error codes of the SyncWave Protocol (SWP v1)."""

MALFORMED = 400
LOGIN_FAILED = 401
FORBIDDEN = 403
NOT_FOUND = 404
CONFLICT = 409
TOO_LARGE = 413
HASH_MISMATCH = 422
RATE_LIMITED = 429
INTERNAL = 500
SERVER_FULL = 503


class ProtocolError(Exception):
    """A request that must be answered with ERROR{code, reason}."""

    def __init__(self, code, reason):
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason
