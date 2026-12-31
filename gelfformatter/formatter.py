"""Logging formatter for Graylog Extended Log Format (GELF).

This module implements a custom formatter for the Python standard library `logging`_
module that conforms to the `GELF Payload Specification Version 1.1`_.

.. _logging:
   https://docs.python.org/3/library/logging.html

.. _GELF Payload Specification Version 1.1:
   https://go2docs.graylog.org/5-0/getting_in_log_data/gelf.html?Highlight=Payload#GELFPayloadSpecification
"""

from __future__ import annotations

import json
import logging
import socket
from typing import Any

GELF_VERSION: str = "1.1"
"""GELF specification version."""

GELF_LEVELS: dict[int, int] = {
    logging.DEBUG: 7,
    logging.INFO: 6,
    logging.WARNING: 4,
    logging.ERROR: 3,
    logging.CRITICAL: 2,
}
"""Map of logging levels vs syslog levels."""

GELF_IGNORED_ATTRS: list[str] = ["id"]
"""Attributes prohibited by the GELF specification."""

RESERVED_ATTRS: tuple[str, ...] = (
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "taskName",
    "thread",
    "threadName",
)
"""The `logging.LogRecord`_ attributes that should be ignored by default.

.. _logging.LogRecord:
   https://docs.python.org/3/library/logging.html#logrecord-attributes
"""


def _gelf_level(levelno: int) -> int:
    """Maps a Python logging level number to a GELF/syslog severity.

    Exact entries in `GELF_LEVELS` take precedence. Unrecognized custom levels
    map by numeric threshold to the nearest standard severity band.
    """
    if levelno in GELF_LEVELS:
        return GELF_LEVELS[levelno]
    if levelno >= logging.CRITICAL:
        return GELF_LEVELS[logging.CRITICAL]
    if levelno >= logging.ERROR:
        return GELF_LEVELS[logging.ERROR]
    if levelno >= logging.WARNING:
        return GELF_LEVELS[logging.WARNING]
    if levelno >= logging.INFO:
        return GELF_LEVELS[logging.INFO]
    return GELF_LEVELS[logging.DEBUG]


def _prefix(value: str) -> str:
    """Prefixes a string with an underscore.

    Args:
        value: The string to prefix.

    Returns:
        The prefixed string.
    """
    return value if value.startswith("_") else f"_{value}"


def _remove_ignored_attrs(
    value: Any,
    ignored: set[str],
    _seen: dict[int, Any] | None = None,
) -> Any:
    """Recursively removes ignored keys from nested dicts, lists, and tuples.

    Args:
        value: The attribute value to filter.
        ignored: Set of key names to remove from nested dictionaries.
        _seen: Internal map of visited container IDs to filtered copies for
            cycle and shared-reference handling.

    Returns:
        A filtered copy for container values, or the original value for
        non-container types.
    """
    if not isinstance(value, (dict, list, tuple)):
        return value

    if _seen is None:
        _seen = {}

    obj_id = id(value)
    if obj_id in _seen:
        return _seen[obj_id]

    if isinstance(value, dict):
        filtered_dict: dict[Any, Any] = {}
        _seen[obj_id] = filtered_dict
        for key, item in value.items():
            if not (isinstance(key, str) and key in ignored):
                filtered_dict[key] = _remove_ignored_attrs(item, ignored, _seen)
        return filtered_dict

    if isinstance(value, list):
        filtered_list: list[Any] = []
        _seen[obj_id] = filtered_list
        for item in value:
            filtered_list.append(_remove_ignored_attrs(item, ignored, _seen))
        return filtered_list

    filtered_tuple = tuple(
        _remove_ignored_attrs(item, ignored, _seen) for item in value
    )
    _seen[obj_id] = filtered_tuple
    return filtered_tuple


class GelfFormatter(logging.Formatter):
    """A custom logging formatter for GELF.

    This formatter extends the Python standard library `logging.Formatter`_ and conforms
    to the GELF specification.

    Attributes:
        allowed_reserved_attrs: A list of reserved `logging.LogRecord`_ attributes that
        should not be ignored but rather included as additional fields.

        ignored_attrs: A list of additional attributes passed to a `logging.LogRecord`_
        via the `extra` keyword that will be ignored in addition to the reserved fields
        and not be present in the ouput.

        recursive_ignore: When True, keys in `ignored_attrs` are also removed
        recursively from nested dictionaries (including those inside lists and tuples).
        Defaults to False.

    .. _logging.Formatter:
       https://docs.python.org/3/library/logging.html#logging.Formatter

    .. _logging.LogRecord:
       https://docs.python.org/3/library/logging.html#logrecord-attributes
    """

    allowed_reserved_attrs: list[str]
    ignored_attrs: list[str]
    recursive_ignore: bool
    _hostname: str

    def __init__(
        self,
        allowed_reserved_attrs: list[str] | None = None,
        ignored_attrs: list[str] | None = None,
        recursive_ignore: bool = False,
    ) -> None:
        """Initializes a GelfFormatter."""
        super().__init__()
        self.allowed_reserved_attrs = allowed_reserved_attrs or []
        self.ignored_attrs = ignored_attrs or []
        self.recursive_ignore = recursive_ignore
        self._hostname = socket.gethostname()

    def format(self, record: logging.LogRecord) -> str:
        """Formats a log record according to the GELF specification.

        Overrides `logging.Formatter.format`_.

        Args:
            record: The original log record that should be formatted
                as a GELF log message.

        Returns:
            The serialized JSON GELF log message.

        .. _logging.Formatter.format:
           https://docs.python.org/3/library/logging.html#logging.Formatter.format
        """
        return json.dumps(self.to_dict(record))

    def to_dict(self, record: logging.LogRecord) -> dict[str, Any]:
        """Build the GELF fields for a log record before JSON serialization.

        Subclasses can override this method to customize the message returned
        by format(). Each call returns a new dictionary.
        """
        # Base GELF message structure
        log_record: dict[str, Any] = {
            "version": GELF_VERSION,
            "short_message": record.getMessage(),
            "timestamp": record.created,
            "level": _gelf_level(record.levelno),
            "host": self._hostname,
        }

        # Capture exception info, if any
        if record.exc_info:
            log_record["full_message"] = self.formatException(record.exc_info)

        # Set asctime field if required
        if "asctime" in self.allowed_reserved_attrs:
            record.asctime = self.formatTime(record)

        # Compute excluded attributes
        excluded_attrs: list[str] = [
            x for x in RESERVED_ATTRS if x not in self.allowed_reserved_attrs
        ]
        excluded_attrs += self.ignored_attrs

        ignored_attrs_set = (
            set(self.ignored_attrs)
            if self.recursive_ignore and self.ignored_attrs
            else None
        )

        prohibited_gelf_keys = {_prefix(x) for x in GELF_IGNORED_ATTRS}

        # Everything else is considered an additional attribute
        for key, value in record.__dict__.items():
            if key not in GELF_IGNORED_ATTRS and key not in excluded_attrs:
                prefixed_key = _prefix(key)
                if prefixed_key in prohibited_gelf_keys:
                    continue
                if ignored_attrs_set is not None:
                    value = _remove_ignored_attrs(value, ignored_attrs_set)
                try:
                    json.dumps(value)
                except (TypeError, OverflowError, ValueError):
                    # If value is not JSON serializable, convert to string
                    log_record[prefixed_key] = str(value)
                else:
                    log_record[prefixed_key] = value

        return log_record
