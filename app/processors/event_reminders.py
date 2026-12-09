from datetime import date, datetime, timedelta

from app.models import Item


def _event_date(value: str | None) -> date | None:
    if not value:
        return None

    for pattern in ("%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), pattern).date()
        except ValueError:
            continue
    return None


def event_reminder_title(item: Item, today: date) -> str | None:
    if item.category != "pokemon_event":
        return None

    starts_today = _event_date(item.metadata.get("start_date")) == today
    expires_tomorrow = _event_date(item.metadata.get("end_date")) == today + timedelta(days=1)

    if starts_today and expires_tomorrow:
        return "Pokémon Event Starts Today and Ends Tomorrow"
    if starts_today:
        return "Pokémon Event Starts Today"
    if expires_tomorrow:
        return "Pokémon Event Ends Tomorrow"
    return None
