import argparse
import os
from datetime import date
from hashlib import sha256
from pathlib import Path

from dotenv import load_dotenv

from app.collectors.serebii import SerebiiCollector
from app.models import Item
from app.notifiers.bark import BarkNotifier
from app.notifiers.group import NotificationGroup, deliver_notifications
from app.notifiers.ntfy import NtfyNotifier
from app.processors.event_reminders import event_reminder_title
from app.processors.pokemon_enricher import enrich_pokemon
from app.processors.relevance import load_rules, is_relevant
from app.storage import get_setting, init_db, record_item, set_setting


def main(test_notification: bool = False):
    load_dotenv(Path(__file__).resolve().parent / ".env")
    bark = BarkNotifier(
        device_key=os.environ.get("BARK_DEVICE_KEY", ""),
        server=os.environ.get("BARK_SERVER", "https://api.day.app"),
    )
    notifiers = {"Bark": bark}
    if os.environ.get("NTFY_TOPIC", "").strip():
        notifiers["ntfy"] = NtfyNotifier(
            topic=os.environ["NTFY_TOPIC"],
            server=os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
            token=os.environ.get("NTFY_TOKEN", ""),
        )
    notifier = NotificationGroup(list(notifiers.values()))

    if test_notification:
        notifier.notify_new(Item(
            id="watchtower-notification-test",
            source="test",
            category="pokemon_event",
            title="Watchtower test notification",
            metadata={"pokemon": "Pikachu", "location": "Test", "games": "Test"},
        ))
        destinations = "Bark, ntfy" if len(notifiers) > 1 else "Bark (ntfy is disabled)"
        print(f"Test notification accepted by: {destinations}")
        return

    init_db()
    recipients = {}
    for service, destination in notifiers.items():
        address = destination.device_key if service == "Bark" else destination.topic
        identity = sha256(f"{service}\n{destination.server}\n{address}".encode()).hexdigest()
        recipients[identity] = (service, destination)

    today = date.today()
    try:
        collect_events(tuple(recipients), today)
    finally:
        deliver_notifications(recipients, date.today().isoformat())


def collect_events(recipients: tuple[str, ...], today: date):
    rules = load_rules()

    collectors = [
        SerebiiCollector(),
    ]

    first_run = get_setting("bootstrap_complete") != "true"

    if first_run:
        print("First run: importing existing items without notifications")

    for collector in collectors:
        items = collector.fetch()

        for item in items:
            item = enrich_pokemon(item)
            relevant = not first_run and is_relevant(item, rules)
            reminder_title = event_reminder_title(item, today) if relevant else None
            changed = record_item(
                item, recipients if relevant else (), reminder_title, today.isoformat()
            )

            if first_run:
                print("BOOTSTRAP:" if changed else "KNOWN:", item.title)
            elif reminder_title is None:
                if changed:
                    print("NEW:" if relevant else "IGNORED:", item.title)
                else:
                    print("KNOWN:", item.title)

    if first_run:
        set_setting("bootstrap_complete", "true")
        print("Bootstrap complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Watchtower Pokémon event notifications")
    parser.add_argument(
        "--test-notification",
        action="store_true",
        help="Send a test notification to configured Bark/ntfy recipients and exit.",
    )
    args = parser.parse_args()
    main(test_notification=args.test_notification)
