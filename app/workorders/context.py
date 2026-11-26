from pydantic import BaseModel, ConfigDict

from app.diagnostics.models import NonBlank


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fleet_id: NonBlank
    actor_id: NonBlank


def current_actor() -> Actor:
    """Учебный механик учебного автопарка. Авторизация (#45) заменит эту зависимость."""
    return Actor(fleet_id="demo-fleet", actor_id="demo-mechanic-01")
