import io
import os
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import requests

from app.models import Item
from app.processors.event_reminders import event_reminder_title
from app.storage import init_db, set_setting
from main import main


def event(start_date, end_date):
    return Item(
        id="event",
        source="serebii",
        category="pokemon_event",
        title="Pikachu distribution",
        metadata={"pokemon": "Pikachu", "start_date": start_date, "end_date": end_date},
    )


class EventReminderTests(unittest.TestCase):
    def test_incomplete_dates_are_not_guessed(self):
        item = event("October 2026", "No End Date")
        self.assertIsNone(event_reminder_title(item, date(2026, 10, 1)))

    def test_deduplicates_between_runs_and_sends_both_distinct_milestones(self):
        item = event("6 June 2026", "10 June 2026")
        self.assertEqual(self.run_event(item, [5, 6, 6, 7, 9, 9, 10]), [
            "Pokémon Event Starts Today",
            "Pokémon Event Starts Today",
            "Pokémon Event Ends Tomorrow",
            "Pokémon Event Ends Tomorrow",
        ])

    def test_combines_overlapping_reminders_with_same_day_discovery(self):
        item = event("6 June 2026", "7 June 2026")
        self.assertEqual(self.run_event(item, [6, 6], already_bootstrapped=True), [
            "Pokémon Event Starts Today and Ends Tomorrow",
            "Pokémon Event Starts Today and Ends Tomorrow",
        ])

    def test_only_failed_recipient_retries_on_same_day(self):
        posts = self.run_event(
            event("6 June 2026", "10 June 2026"),
            [6, 6, 6],
            already_bootstrapped=True,
            responses=[Mock(), requests.Timeout(), Mock()],
        )
        self.assertEqual(
            [post.args[0] for post in posts],
            ["https://api.day.app/push", "https://ntfy.sh", "https://ntfy.sh"],
        )
        self.assertEqual(posts[1].kwargs["json"], posts[2].kwargs["json"])

    def test_expired_reminder_is_not_retried(self):
        posts = self.run_event(
            event("6 June 2026", "10 June 2026"),
            [6, 7],
            already_bootstrapped=True,
            responses=[requests.Timeout(), Mock()],
        )
        self.assertEqual(len(posts), 2)

    def test_new_event_delivery_retries_on_following_day(self):
        unavailable = requests.Response()
        unavailable.status_code = 503
        posts = self.run_event(
            event("6 June 2026", "10 June 2026"),
            [4, 5],
            already_bootstrapped=True,
            responses=[unavailable, Mock(), Mock()],
        )
        self.assertEqual(
            [post.args[0] for post in posts],
            ["https://api.day.app/push", "https://ntfy.sh", "https://api.day.app/push"],
        )
        self.assertEqual(posts[0].kwargs["json"], posts[2].kwargs["json"])

    def run_event(self, item, days, already_bootstrapped=False, responses=None):
        with (
            TemporaryDirectory() as directory,
            patch("app.storage.DB_PATH", Path(directory) / "watchtower.db"),
            patch.dict(os.environ, {"BARK_DEVICE_KEY": "test-key", "NTFY_TOPIC": "test-topic"}, clear=True),
            patch("main.load_dotenv"),
            patch("main.load_rules", return_value={}),
            patch("main.enrich_pokemon", side_effect=lambda item: item),
            patch("main.SerebiiCollector") as collector,
            patch("main.date") as clock,
            patch("requests.post", side_effect=responses) as post,
            redirect_stdout(io.StringIO()),
        ):
            collector.return_value.fetch.return_value = [item]
            if already_bootstrapped:
                init_db()
                set_setting("bootstrap_complete", "true")
            for day in days:
                clock.today.return_value = date(2026, 6, day)
                main()

            if responses is not None:
                return post.call_args_list
            return [call.kwargs["json"]["title"] for call in post.call_args_list]
