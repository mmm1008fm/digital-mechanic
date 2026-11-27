from app.api.errors import ApiError, request_not_allowed


def stale_preview() -> ApiError:
    return ApiError(409, "stale_preview", "Предпросмотр изменился. Загрузите текущую ревизию.")


def invalid_priority() -> ApiError:
    return ApiError(422, "invalid_input", "Без работ со ссылкой на руководство доступна только ручная оценка.")


def already_confirmed() -> ApiError:
    return ApiError(409, "already_confirmed", "Заявка по этому результату уже подтверждена.")


def request_not_found() -> ApiError:
    return ApiError(404, "not_found", "Заявка не найдена.")


def not_anomaly() -> ApiError:
    return request_not_allowed("Заявку можно готовить только по пригодной записи с отклонением.")


def delivery_in_progress() -> ApiError:
    return ApiError(
        409, "delivery_in_progress", "Передача в ТОиР ещё выполняется. Обновите статус заявки через минуту.", True
    )


def duplicate_risk() -> ApiError:
    return ApiError(
        409,
        "duplicate_risk",
        "Исход прошлой передачи неизвестен: повтор может создать вторую заявку в ТОиР. "
        "Проверьте ТОиР и подтвердите повтор.",
    )
