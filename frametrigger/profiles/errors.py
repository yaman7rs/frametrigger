"""Errors for setups.

`SetupError` messages are shown to players in the UI as they are, so they must be
short, plain and free of jargon. Technical details for the log go in `detail`.
"""

from __future__ import annotations


class SetupError(Exception):
    """A setup or setup file can't be used. `str(err)` is safe to show to the player."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail  # for the log only, never shown in the UI

    def __str__(self) -> str:
        return self.message


# Messages used in more than one place.
NOT_A_SETUP = "This file isn't a FrameTrigger setup."
DAMAGED = "This setup file is damaged. Ask for a new copy."
TOO_BIG = "This file is too big to be a FrameTrigger setup."
NEWER_APP = "This setup was made with a newer FrameTrigger. Please update the app."
NOT_FOUND = "This setup couldn't be found. It may have been deleted."
