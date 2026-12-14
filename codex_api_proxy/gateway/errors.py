class GatewayError(Exception):
    def __init__(self, status: int, message: str, code: str = "gateway_error"):
        super().__init__(message)
        self.status = status
        self.code = code


class ConfigError(ValueError):
    """An invalid gateway configuration, safe to show without secret values."""
