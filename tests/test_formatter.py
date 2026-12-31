import json
import logging
import time
import traceback
from io import StringIO
from unittest import TestCase
from unittest.mock import MagicMock, patch

from gelfformatter.formatter import (
    GELF_LEVELS,
    GelfFormatter,
    _prefix,
    _remove_ignored_attrs,
)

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

    def testCustomLevels(self):
        formatter = GelfFormatter()
        self.log_handler.setFormatter(formatter)

        cases = [
            (-10, 7),
            (logging.NOTSET, 7),
            (5, 7),
            (19, 7),
            (25, 6),
            (29, 6),
            (35, 4),
            (39, 4),
            (45, 3),
            (49, 3),
            (55, 2),
            (60, 2),
        ]

        for levelno, expected in cases:
            record = logging.makeLogRecord({"msg": MSG, "levelno": levelno})
            self.assertEqual(formatter.to_dict(record)["level"], expected)
            self.assertEqual(json.loads(formatter.format(record))["level"], expected)

        self.logger.log(25, MSG)
        self.assertEqual(json.loads(self.buffer.getvalue())["level"], 6)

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

    def testRecursiveIgnoreDisabledByDefault(self):
        formatter = GelfFormatter(ignored_attrs=["secret", "password"])
        self.log_handler.setFormatter(formatter)

        self.logger.info(
            MSG,
            extra={
                "connection": "local",
                "secret": "verySecret!",
                "mysql": {"user": "test", "password": "will_be_logged"},
            },
        )

        gelf = json.loads(self.buffer.getvalue())
        self.assertNotIn("_secret", gelf)
        self.assertEqual(gelf["_connection"], "local")
        self.assertEqual(gelf["_mysql"], {"user": "test", "password": "will_be_logged"})

    def testRecursiveIgnoreNestedDicts(self):
        formatter = GelfFormatter(
            ignored_attrs=["secret", "password"],
            recursive_ignore=True,
        )
        self.log_handler.setFormatter(formatter)

        self.logger.info(
            MSG,
            extra={
                "connection": "local",
                "secret": "verySecret!",
                "mysql": {"user": "test", "password": "hidden"},
                "deep": {
                    "first": 1,
                    "secret": "drop-me",
                    "nested": {
                        "alpha": "a",
                        "password": "also-hidden",
                        "beta": "b",
                        "deeper": {"password": "gone", "gamma": "c"},
                    },
                    "second": 2,
                },
                "only_secret": {"secret": "gone"},
            },
        )

        gelf = json.loads(self.buffer.getvalue())
        self.assertNotIn("_secret", gelf)
        self.assertEqual(gelf["_connection"], "local")
        self.assertEqual(gelf["_mysql"], {"user": "test"})
        self.assertEqual(
            gelf["_deep"],
            {
                "first": 1,
                "nested": {
                    "alpha": "a",
                    "beta": "b",
                    "deeper": {"gamma": "c"},
                },
                "second": 2,
            },
        )
        self.assertEqual(list(gelf["_deep"].keys()), ["first", "nested", "second"])
        self.assertEqual(
            list(gelf["_deep"]["nested"].keys()), ["alpha", "beta", "deeper"]
        )
        self.assertEqual(gelf["_only_secret"], {})

    def testRecursiveIgnoreRuntimeToggleAndEmptyIgnoredAttrs(self):
        formatter = GelfFormatter(ignored_attrs=["password"])
        record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "mysql": {"user": "test", "password": "secret"},
            }
        )

        self.assertEqual(
            formatter.to_dict(record)["_mysql"],
            {"user": "test", "password": "secret"},
        )

        formatter.recursive_ignore = True
        self.assertEqual(formatter.to_dict(record)["_mysql"], {"user": "test"})

        empty_formatter = GelfFormatter(recursive_ignore=True)
        self.assertEqual(
            empty_formatter.to_dict(record)["_mysql"],
            {"user": "test", "password": "secret"},
        )

    def testRecursiveIgnoreListsAndTuples(self):
        formatter = GelfFormatter(
            ignored_attrs=["password", "token"],
            recursive_ignore=True,
        )
        record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "users": [
                    {"user": "alice", "password": "123"},
                    [{"user": "bob", "token": "abc"}],
                    "password",
                ],
                "creds": (
                    {"user": "carol", "password": "456", "role": "password"},
                    "token",
                ),
            }
        )

        fields = formatter.to_dict(record)
        self.assertEqual(
            fields["_users"],
            [{"user": "alice"}, [{"user": "bob"}], "password"],
        )
        self.assertIsInstance(fields["_creds"], tuple)
        self.assertEqual(
            fields["_creds"],
            ({"user": "carol", "role": "password"}, "token"),
        )

        serialized = json.loads(formatter.format(record))
        self.assertEqual(
            serialized["_creds"],
            [{"user": "carol", "role": "password"}, "token"],
        )

    def testRecursiveIgnoreDoesNotMutateOriginalObjects(self):
        formatter = GelfFormatter(
            ignored_attrs=["password"],
            recursive_ignore=True,
        )
        self.log_handler.setFormatter(formatter)

        mysql = {"user": "test", "password": "secret"}
        entries = [{"name": "a", "password": "123"}]
        pair = ({"name": "b", "password": "456"},)
        record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "mysql": mysql,
                "entries": entries,
                "pair": pair,
            }
        )

        fields = formatter.to_dict(record)
        self.assertEqual(fields["_mysql"], {"user": "test"})
        self.assertEqual(fields["_entries"], [{"name": "a"}])
        self.assertEqual(fields["_pair"], ({"name": "b"},))

        self.assertEqual(mysql, {"user": "test", "password": "secret"})
        self.assertEqual(entries, [{"name": "a", "password": "123"}])
        self.assertEqual(pair, ({"name": "b", "password": "456"},))
        self.assertIs(record.mysql, mysql)
        self.assertIs(record.entries, entries)
        self.assertIs(record.pair, pair)

    def testRecursiveIgnorePreservesReservedAndGelfNamesInNestedDicts(self):
        formatter = GelfFormatter(
            ignored_attrs=["password"],
            recursive_ignore=True,
        )
        self.log_handler.setFormatter(formatter)

        self.logger.info(
            MSG,
            extra={
                "id": "top-level-prohibited",
                "user": {
                    "id": 42,
                    "name": "alice",
                    "message": "hello",
                    "password": "secret",
                },
            },
        )

        gelf = json.loads(self.buffer.getvalue())
        self.assertNotIn("_id", gelf)
        self.assertEqual(
            gelf["_user"],
            {"id": 42, "name": "alice", "message": "hello"},
        )

    def testRecursiveIgnoreNonStringKeysScalarsAndNonSerializable(self):
        formatter = GelfFormatter(
            ignored_attrs=["secret"],
            recursive_ignore=True,
        )
        record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "scalar_int": 123,
                "scalar_none": None,
                "int_keys": {1: "one", "secret": "drop"},
                "non_serializable_kept": {"tags": {1, 2}, "secret": "leak-me-not"},
                "non_serializable_ignored": {"ok": True, "secret": object()},
            }
        )

        fields = formatter.to_dict(record)
        self.assertEqual(fields["_scalar_int"], 123)
        self.assertIsNone(fields["_scalar_none"])
        self.assertEqual(fields["_int_keys"], {1: "one"})
        self.assertIsInstance(fields["_non_serializable_kept"], str)
        self.assertNotIn("leak-me-not", fields["_non_serializable_kept"])
        self.assertNotIn("secret", fields["_non_serializable_kept"])
        self.assertEqual(fields["_non_serializable_ignored"], {"ok": True})

        gelf = json.loads(formatter.format(record))
        self.assertEqual(gelf["_int_keys"], {"1": "one"})
        self.assertEqual(gelf["_non_serializable_ignored"], {"ok": True})

    def testRecursiveIgnoreSharedAndCyclicStructures(self):
        formatter = GelfFormatter(
            ignored_attrs=["password"],
            recursive_ignore=True,
        )

        shared_dict = {"user": "alice", "password": "secret"}
        shared_tuple = ({"user": "bob", "password": "secret"},)
        dag_record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "payload": {
                    "primary": shared_dict,
                    "replica": shared_dict,
                    "tuples": (shared_tuple, shared_tuple),
                },
            }
        )
        dag_gelf = json.loads(formatter.format(dag_record))
        self.assertEqual(
            dag_gelf["_payload"],
            {
                "primary": {"user": "alice"},
                "replica": {"user": "alice"},
                "tuples": [[{"user": "bob"}], [{"user": "bob"}]],
            },
        )
        self.assertEqual(shared_dict, {"user": "alice", "password": "secret"})

        # Cycle under an ignored key is pruned cleanly and serializes without error
        pruned_cycle = {"user": "alice"}
        pruned_cycle["password"] = pruned_cycle
        pruned_record = logging.makeLogRecord(
            {"msg": MSG, "levelno": logging.INFO, "data": pruned_cycle}
        )
        self.assertEqual(
            json.loads(formatter.format(pruned_record))["_data"],
            {"user": "alice"},
        )

        # Remaining cycles fall back to str() without leaking ignored keys
        cyclic_dict = {"user": "alice", "password": "secret"}
        cyclic_dict["self"] = cyclic_dict
        cyclic_dict_record = logging.makeLogRecord(
            {"msg": MSG, "levelno": logging.INFO, "data": cyclic_dict}
        )
        cyclic_dict_gelf = json.loads(formatter.format(cyclic_dict_record))
        self.assertIsInstance(cyclic_dict_gelf["_data"], str)
        self.assertNotIn("password", cyclic_dict_gelf["_data"])
        self.assertNotIn("secret", cyclic_dict_gelf["_data"])
        self.assertIn("alice", cyclic_dict_gelf["_data"])
        self.assertIn("password", cyclic_dict)

        cyclic_list = [{"user": "alice", "password": "secret"}]
        cyclic_list.append(cyclic_list)
        cyclic_list_record = logging.makeLogRecord(
            {"msg": MSG, "levelno": logging.INFO, "data": cyclic_list}
        )
        cyclic_list_gelf = json.loads(formatter.format(cyclic_list_record))
        self.assertIsInstance(cyclic_list_gelf["_data"], str)
        self.assertNotIn("password", cyclic_list_gelf["_data"])
        self.assertNotIn("secret", cyclic_list_gelf["_data"])
        self.assertIn("alice", cyclic_list_gelf["_data"])
        self.assertIn("password", cyclic_list[0])

    def testCyclicValueWithoutRecursiveIgnore(self):
        formatter = GelfFormatter()
        cyclic: dict[str, object] = {"ok": 1}
        cyclic["self"] = cyclic
        record = logging.makeLogRecord(
            {"msg": MSG, "levelno": logging.INFO, "payload": cyclic}
        )

        fields = formatter.to_dict(record)
        self.assertIsInstance(fields["_payload"], str)
        self.assertEqual(fields, json.loads(formatter.format(record)))

    def testProhibitedIdAndUnderscoreIdIgnored(self):
        formatter = GelfFormatter()
        record = logging.makeLogRecord(
            {
                "msg": MSG,
                "levelno": logging.INFO,
                "id": "blocked",
                "_id": "also-blocked",
                "__id": "allowed",
            }
        )

        fields = formatter.to_dict(record)
        self.assertNotIn("_id", fields)
        self.assertEqual(fields["__id"], "allowed")
        self.assertEqual(fields, json.loads(formatter.format(record)))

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

    def testRemoveIgnoredAttrsCycles(self):
        cyclic_dict = {"user": "alice", "password": "secret"}
        cyclic_dict["self"] = cyclic_dict
        filtered_dict = _remove_ignored_attrs(cyclic_dict, {"password"})
        self.assertEqual(set(filtered_dict.keys()), {"user", "self"})
        self.assertIs(filtered_dict["self"], filtered_dict)
        self.assertIsNot(filtered_dict, cyclic_dict)
        self.assertIn("password", cyclic_dict)

        cyclic_list = [{"user": "alice", "password": "secret"}]
        cyclic_list.append(cyclic_list)
        filtered_list = _remove_ignored_attrs(cyclic_list, {"password"})
        self.assertEqual(filtered_list[0], {"user": "alice"})
        self.assertIs(filtered_list[1], filtered_list)
        self.assertIsNot(filtered_list, cyclic_list)

        holder = []
        cyclic_tuple = ({"user": "alice", "password": "secret"}, holder)
        holder.append(cyclic_tuple)
        filtered_tuple = _remove_ignored_attrs(cyclic_tuple, {"password"})
        self.assertEqual(filtered_tuple[0], {"user": "alice"})
        self.assertIsInstance(filtered_tuple, tuple)
        self.assertIsInstance(filtered_tuple[1], list)

    def testChomp(self):
        self.assertEqual(chomp("foo\r\n"), "foo")
        self.assertEqual(chomp("foo\n"), "foo")
        self.assertEqual(chomp("foo"), "foo")
