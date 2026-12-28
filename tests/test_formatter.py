import json
import logging
import time
import traceback
from io import StringIO
from unittest import TestCase
from unittest.mock import MagicMock, patch

from gelfformatter.formatter import GELF_LEVELS, GelfFormatter, _prefix

TIME = 1556565019.768748
TIME_NS = 1556565019768748000  # TIME in nanoseconds for Python 3.13+
HOST = "server-x"
MSG = "test message"


def chomp(x):
    if x.endswith("\r\n"):
        return x[:-2]
    if x.endswith(("\n", "\r")):
        return x[:-1]
    return x


@patch("logging.time.time_ns", MagicMock(return_value=TIME_NS))
@patch("logging.time.time", MagicMock(return_value=TIME))
@patch("socket.gethostname", MagicMock(return_value=HOST))
class TestGelfFormatter(TestCase):
    def setUp(self):
        self.logger = logging.getLogger("test")
        self.logger.setLevel(logging.DEBUG)

        self.buffer = StringIO()
        self.log_handler = logging.StreamHandler(self.buffer)

        self.logger.addHandler(self.log_handler)
        self.addCleanup(self.logger.removeHandler, self.log_handler)

    def testBase(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        self.logger.info(MSG)

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(
            gelf,
            {
                "version": "1.1",
                "short_message": MSG,
                "timestamp": TIME,
                "host": HOST,
                "level": 6,
            },
        )

    def testToDictReturnsGelfFields(self):
        formatter = GelfFormatter(ignored_attrs=["ignored"])
        record = logging.makeLogRecord(
            {
                "msg": "hello %s",
                "args": ("world",),
                "levelno": logging.INFO,
                "ignored": True,
                "count": 3,
            }
        )

        fields = formatter.to_dict(record)

        self.assertEqual(fields["short_message"], "hello world")
        self.assertEqual(fields["_count"], 3)
        self.assertNotIn("_ignored", fields)
        self.assertEqual(fields, json.loads(formatter.format(record)))

    def testFormatUsesOverriddenToDict(self):
        class CustomFormatter(GelfFormatter):
            def to_dict(self, record):
                fields = super().to_dict(record)
                fields["_service"] = fields.pop("_app")
                return fields

        self.log_handler.setFormatter(CustomFormatter())
        self.logger.info(MSG, extra={"app": "orders"})

        fields = json.loads(self.buffer.getvalue())
        self.assertEqual(fields["_service"], "orders")
        self.assertNotIn("_app", fields)

    def testExtra(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        extra = {
            "string": "bar",
            "int": 1,
            "float": 1.2,
            "bool": True,
            "array": [1, 2, 3],
            "object": {"a": "b"},
        }
        self.logger.info(MSG, extra=extra)

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(
            gelf,
            {
                "version": "1.1",
                "short_message": MSG,
                "timestamp": TIME,
                "host": HOST,
                "level": 6,
                "_string": extra["string"],
                "_int": extra["int"],
                "_float": extra["float"],
                "_bool": extra["bool"],
                "_array": extra["array"],
                "_object": extra["object"],
            },
        )

    def testExcInfo(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        try:
            raise ValueError("some error")
        except ValueError:
            full_message = chomp(traceback.format_exc())
            self.logger.exception(MSG)

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(gelf["full_message"], full_message)

    def testDisabledExcInfo(self):
        self.log_handler.setFormatter(GelfFormatter())
        self.logger.info(MSG, exc_info=False)
        self.assertNotIn("full_message", json.loads(self.buffer.getvalue()))

    def testAsctime(self):
        formatter = GelfFormatter(allowed_reserved_attrs=["asctime"])

        # Set time converter to have consistent results when testing
        # in different timezones
        formatter.converter = time.gmtime

        self.log_handler.setFormatter(formatter)

        self.logger.info(MSG)

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(gelf["_asctime"], "2019-04-29 19:10:19,768")

    def testLevels(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        for logging_level, syslog_level in GELF_LEVELS.items():
            self.logger.log(logging_level, MSG)
            gelf = json.loads(self.buffer.getvalue())
            self.assertEqual(
                gelf,
                {
                    "version": "1.1",
                    "short_message": MSG,
                    "timestamp": TIME,
                    "host": HOST,
                    "level": syslog_level,
                },
            )
            self.buffer.truncate(0)
            self.buffer.seek(0)

    def testLogRecordAddFields(self):
        formatter = GelfFormatter(
            allowed_reserved_attrs=["module", "filename", "this should be ignored"]
        )
        self.log_handler.setFormatter(formatter)

        self.logger.info(MSG)

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(
            gelf,
            {
                "version": "1.1",
                "short_message": MSG,
                "timestamp": TIME,
                "host": HOST,
                "level": 6,
                "_filename": "test_formatter.py",
                "_module": "test_formatter",
            },
        )

    def testAdditionalReservedAttrs(self):
        formatter = GelfFormatter(ignored_attrs=["secret"])
        self.log_handler.setFormatter(formatter)

        self.logger.info(MSG, extra={"allowed": "it is", "secret": "denied"})

        gelf = json.loads(self.buffer.getvalue())
        self.assertEqual(
            gelf,
            {
                "version": "1.1",
                "short_message": MSG,
                "timestamp": TIME,
                "host": HOST,
                "level": 6,
                "_allowed": "it is",
            },
        )

    def testNonSerializable(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        # Pass a non-JSON-serializable object (a set)
        self.logger.info(MSG, extra={"data": {1, 2, 3}})

        gelf = json.loads(self.buffer.getvalue())
        # Non-serializable values are converted to strings
        self.assertIn("_data", gelf)
        self.assertIn("1", gelf["_data"])
        self.assertIn("2", gelf["_data"])
        self.assertIn("3", gelf["_data"])


class TestUtilityMethods(TestCase):
    def testUnderscorePrefix(self):
        self.assertEqual(_prefix("foo"), "_foo")
        self.assertEqual(_prefix("_foo"), "_foo")

    def testChomp(self):
        self.assertEqual(chomp("foo\r\n"), "foo")
        self.assertEqual(chomp("foo\n"), "foo")
        self.assertEqual(chomp("foo"), "foo")
