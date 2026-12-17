"""Walidacja poleceń uzbrajania i rozbrajania z panelu i MCP."""

MAX_COMMAND_AGE_SECONDS = 30


def selected_partitions(payload: dict, configured: dict) -> list[int]:
    if not isinstance(payload, dict):
        raise ValueError("Oczekiwano obiektu JSON")
    allowed = list(configured.values())
    selection = payload.get("partitions", allowed)
    if not isinstance(selection, list) or not selection or any(
        type(number) is not int or number <= 0 or number not in allowed for number in selection
    ):
        raise ValueError("Wybierz co najmniej jedną poprawną strefę Satela")
    return selection
