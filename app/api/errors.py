from fastapi.responses import JSONResponse


class ApiError(Exception):
    """Ошибка контракта HTTP: `{error: {code, message, retryable}}`."""

    def __init__(self, status: int, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable


def error_response(status: int, code: str, message: str, retryable: bool = False) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "retryable": retryable}},
    )


def stale_result() -> ApiError:
    return ApiError(409, "stale_result", "Результат диагностики обновился. Загрузите текущий результат.")


def request_not_allowed(message: str) -> ApiError:
    return ApiError(409, "request_not_allowed", message)
