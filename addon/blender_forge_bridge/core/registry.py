"""Command registry shared by every command module."""
import difflib

COMMANDS = {}


class CommandError(Exception):
    """Structured error that is sent to the client as-is.

    `type` is a short machine-readable name, `details` is merged into the
    error payload (hints, line numbers, stdout, rollback status, ...).
    """

    def __init__(self, type_, message, **details):
        super().__init__(message)
        self.type = type_
        self.message = message
        self.details = details


def command(name=None):
    def deco(fn):
        COMMANDS[name or fn.__name__] = fn
        return fn

    return deco


def suggest(name, commands=None):
    return difflib.get_close_matches(str(name), list(commands or COMMANDS), n=3)
