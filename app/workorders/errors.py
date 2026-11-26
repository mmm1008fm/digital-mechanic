from app.api.errors import ApiError


def stale_preview() -> ApiError:
    return ApiError(409, "stale_preview", "Предпросмотр изменился. Загрузите текущую ревизию.")


def invalid_priority() -> ApiError:
    return ApiError(422, "invalid_input", "Без проверок с источником доступна только ручная оценка.")
