import requests

from app.storage import deliver_pending_notification, pending_notification_ids


class NotificationGroup:
    """Attempt every configured destination before reporting delivery errors."""

    def __init__(self, notifiers):
        self.notifiers = notifiers

    def notify_new(self, item):
        self._send("notify_new", item)

    def notify_updated(self, item):
        self._send("notify_updated", item)

    def notify_reminder(self, item, title):
        self._send("notify_reminder", item, title)

    def _send(self, method, *args):
        errors = []
        for notifier in self.notifiers:
            try:
                getattr(notifier, method)(*args)
            except requests.RequestException as error:
                errors.append(error)
        if errors:
            raise errors[0]


def deliver_notifications(recipients, day: str):
    for notification_id in pending_notification_ids(day, set(recipients)):
        try:
            with deliver_pending_notification(notification_id) as pending:
                if pending is None:
                    continue
                recipient, item, title = pending
                service, notifier = recipients[recipient]
                try:
                    if title is None:
                        notifier.notify_new(item)
                    else:
                        notifier.notify_reminder(item, title)
                except requests.RequestException as error:
                    response = error.response
                    if (
                        response is None
                        or response.status_code in (408, 429)
                        or response.status_code >= 500
                    ):
                        raise
                    print(f"{service} rejected notification for {item.title} (HTTP {response.status_code}).")
        except requests.RequestException as error:
            reason = (
                f"HTTP {error.response.status_code}"
                if error.response is not None
                else type(error).__name__
            )
            print(f"{service} delivery failed for {item.title} ({reason}). Will retry on the next run.")
