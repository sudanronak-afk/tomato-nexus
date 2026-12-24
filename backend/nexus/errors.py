"""OpenAI-shaped errors. Messages never include credentials, raw PII or upstream bodies."""


class APIError(Exception):
    def __init__(self, status: int, message: str, type_: str, code: str, param: str | None = None, headers: dict | None = None, extra: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.type, self.code, self.param = status, message, type_, code, param
        self.headers = headers or {}
        self.extra = extra or {}

    def body(self, request_id: str | None = None) -> dict:
        err = {"message": self.message, "type": self.type, "param": self.param, "code": self.code, **self.extra}
        if request_id:
            err["request_id"] = request_id
        return {"error": err}


def unauthorized(msg: str = "Invalid or missing API key.") -> APIError:
    return APIError(401, msg, "authentication_error", "invalid_api_key", headers={"WWW-Authenticate": "Bearer"})


def rate_limited(retry_after: int, limit: int) -> APIError:
    return APIError(429, f"Rate limit of {limit} requests per minute exceeded.", "rate_limit_error", "rate_limit_exceeded",
                    headers={"Retry-After": str(max(1, retry_after))})


def budget_exceeded(msg: str) -> APIError:
    return APIError(429, msg, "insufficient_quota", "budget_exceeded")


def bad_request(msg: str, code: str = "invalid_request", param: str | None = None) -> APIError:
    return APIError(400, msg, "invalid_request_error", code, param)


def policy_violation(topic: str) -> APIError:
    return APIError(400, "Request blocked by this team's content policy.", "policy_violation", "content_policy_violation", extra={"topic": topic})


def unavailable(msg: str, code: str = "no_provider_available") -> APIError:
    return APIError(503, msg, "service_unavailable", code, headers={"Retry-After": "10"})
