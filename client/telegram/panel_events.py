"""Coalesce directory notifications before they reach the UI queue."""

from threading import Lock


def queue_panel_events(dispatch, notify):
    lock = Lock()
    directory_pending = False

    def deliver_directory_change(event):
        nonlocal directory_pending
        with lock:
            directory_pending = False
        notify(event)

    def receive(event):
        nonlocal directory_pending
        if event.kind != "chats":
            dispatch(notify, event)
            return
        # A directory event carries no row data. The panel will read the
        # latest directory, so one pending notification covers the burst.
        with lock:
            if directory_pending:
                return
            directory_pending = True
        dispatch(deliver_directory_change, event)

    return receive
