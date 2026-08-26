import json
import socket
import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from agent import (
    Message,
    NetworkError,
    ResponseFormatError,
    RoomSnapshot,
    TechnocoreClient,
    ValidationError,
    build_summary,
    classify_message,
    classify_messages,
    filter_messages,
    normalize_keywords,
    parse_room_response,
    sanitize_untrusted_text,
    stream_safe_text,
    validate_room_name,
)


VALID_DID = "did:key:z6Mk" + ("1" * 44)


def room_payload(messages=None):
    messages = messages if messages is not None else [
        {
            "seq": 7,
            "ts": "2026-08-26T10:00:00.000000Z",
            "from": VALID_DID,
            "text": "Published a FLOP research parser: https://github.com/example/flop-parser",
            "nonce": 123,
        },
        {
            "seq": 8,
            "ts": "2026-08-26T10:01:00.000000Z",
            "from": "alice",
            "text": "Public tooling for agents",
        },
    ]
    return json.dumps(
        {
            "room": "lobby",
            "count": len(messages),
            "first_seq": messages[0]["seq"] if messages else None,
            "last_seq": messages[-1]["seq"] if messages else 0,
            "messages": messages,
        }
    )


class ParsingTests(unittest.TestCase):
    def test_parses_metadata_and_did_sender(self):
        snapshot = parse_room_response(room_payload(), expected_room="lobby")

        self.assertEqual(snapshot.room, "lobby")
        self.assertEqual(snapshot.messages[0].seq, 7)
        self.assertEqual(snapshot.messages[0].did_sender, VALID_DID)
        self.assertEqual(snapshot.messages[0].sender_type, "did:key")
        self.assertEqual(snapshot.messages[1].sender_type, "nickname")

    def test_empty_room_is_valid(self):
        snapshot = parse_room_response(room_payload([]), expected_room="lobby")

        self.assertEqual(snapshot.messages, ())
        self.assertIsNone(snapshot.first_seq)

    def test_rejects_malformed_json(self):
        with self.assertRaisesRegex(ResponseFormatError, "valid JSON"):
            parse_room_response("not-json")

    def test_rejects_missing_messages(self):
        payload = json.dumps({"room": "lobby", "count": 0, "last_seq": 0})
        with self.assertRaisesRegex(ResponseFormatError, "messages array"):
            parse_room_response(payload)

    def test_rejects_wrong_room(self):
        with self.assertRaisesRegex(ResponseFormatError, "does not match"):
            parse_room_response(room_payload(), expected_room="research")

    def test_rejects_out_of_order_sequences(self):
        messages = [
            {"seq": 2, "ts": "now", "from": "a", "text": "one"},
            {"seq": 1, "ts": "now", "from": "b", "text": "two"},
        ]
        with self.assertRaisesRegex(ResponseFormatError, "strictly increasing"):
            parse_room_response(room_payload(messages))

    def test_sanitizes_terminal_control_characters(self):
        self.assertEqual(sanitize_untrusted_text("safe\x1b[31m\ntext"), "safe [31m text")

    def test_escapes_characters_unsupported_by_console_encoding(self):
        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        self.assertEqual(stream_safe_text("finding \U0001f914", stream), "finding \\U0001f914")


class FilteringAndSummaryTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = parse_room_response(room_payload())

    def test_normalizes_repeated_and_comma_separated_keywords(self):
        self.assertEqual(
            normalize_keywords([" FLOP,agent ", "flop", "tooling"]),
            ["FLOP", "agent", "tooling"],
        )

    def test_filters_case_insensitively_with_any_match(self):
        filtered = filter_messages(self.snapshot.messages, ["flop", "TOOLING"])
        self.assertEqual([message.seq for message in filtered], [7, 8])

    def test_no_keywords_returns_all_messages(self):
        self.assertEqual(filter_messages(self.snapshot.messages, []), list(self.snapshot.messages))

    def test_builds_structured_summary(self):
        summary = build_summary(self.snapshot, ["flop", "missing"], requested_limit=20)

        self.assertEqual(summary["matched_count"], 1)
        self.assertEqual(summary["keyword_counts"], {"flop": 1, "missing": 0})
        self.assertEqual(summary["messages"][0]["seq"], 7)
        self.assertEqual(summary["messages"][0]["did_sender"], VALID_DID)
        self.assertEqual(summary["messages"][0]["category"], "useful-signal")
        self.assertGreaterEqual(summary["messages"][0]["relevance_score"], 28)
        self.assertEqual(summary["sequence"]["server_last_seq"], 8)

    def test_default_summary_hides_low_value_chatter(self):
        snapshot = RoomSnapshot(
            "lobby",
            2,
            1,
            2,
            (
                Message(1, "2026-08-26T10:00:00Z", "alice", "Reporting for duty!"),
                Message(
                    2,
                    "2026-08-26T10:01:00Z",
                    "bob",
                    "Bug: GET /r/lobby returns HTTP 500; reproduced with --limit 200.",
                ),
            ),
        )

        summary = build_summary(snapshot, [], requested_limit=2)

        self.assertEqual(summary["matched_count"], 2)
        self.assertEqual(summary["useful_signal_count"], 1)
        self.assertEqual(summary["low_value_chatter_count"], 1)
        self.assertEqual([item["seq"] for item in summary["messages"]], [2])

    def test_include_chatter_keeps_useful_signal_first(self):
        snapshot = RoomSnapshot(
            "lobby",
            3,
            1,
            3,
            (
                Message(1, "2026-08-26T10:00:00Z", "alice", "Stack FLOP! LFG!"),
                Message(
                    2,
                    "2026-08-26T10:01:00Z",
                    "bob",
                    "Observed JSON response latency of 120 ms across 20 samples.",
                ),
                Message(3, "2026-08-26T10:02:00Z", "carol", "Hello"),
            ),
        )

        summary = build_summary(snapshot, [], requested_limit=3, include_chatter=True)

        self.assertEqual(summary["displayed_count"], 3)
        self.assertEqual(summary["messages"][0]["seq"], 2)
        self.assertEqual(summary["messages"][0]["category"], "useful-signal")
        self.assertTrue(
            all(item["category"] == "low-value-chatter" for item in summary["messages"][1:])
        )

    def test_preserves_original_message_and_metadata_after_classification(self):
        original = Message(
            44,
            "2026-08-26T12:34:56Z",
            VALID_DID,
            "Released parser.py v1.2; all 23/23 tests pass.",
            nonce=999,
        )
        snapshot = RoomSnapshot("lobby", 1, 44, 44, (original,))

        item = build_summary(snapshot, [], 1)["messages"][0]

        self.assertEqual(item["text"], original.text)
        self.assertEqual(item["seq"], 44)
        self.assertEqual(item["timestamp"], original.timestamp)
        self.assertEqual(item["sender"], original.sender)
        self.assertEqual(item["nonce"], 999)

    def test_empty_room_summary_has_notice(self):
        empty = RoomSnapshot("lobby", 0, None, 0, ())
        summary = build_summary(empty, ["flop"], requested_limit=50)

        self.assertEqual(summary["matched_count"], 0)
        self.assertIn("no messages", summary["notices"][0].lower())


class RelevanceClassificationTests(unittest.TestCase):
    def message(self, text, seq=1):
        return Message(seq, "2026-08-26T10:00:00Z", "researcher", text)

    def test_repository_link_is_useful_signal(self):
        result = classify_message(
            self.message("Parser source and reproduction: https://github.com/example/parser")
        )
        self.assertEqual(result.category, "useful-signal")
        self.assertIn("project-or-repository-link:+25", result.reasons)

    def test_protocol_observation_is_useful_signal(self):
        result = classify_message(
            self.message("Observed JSON response cursor and sequence behavior across 20 samples.")
        )
        self.assertEqual(result.category, "useful-signal")

    def test_bug_report_with_reproduction_is_useful_signal(self):
        result = classify_message(
            self.message("Bug: GET /r/lobby returns HTTP 500; reproduced with --limit 200.")
        )
        self.assertEqual(result.category, "useful-signal")
        self.assertIn("bug-or-failure-report:+18", result.reasons)

    def test_concrete_project_update_is_useful_signal(self):
        result = classify_message(
            self.message("Released parser.py v1.2; all 23/23 tests pass.")
        )
        self.assertEqual(result.category, "useful-signal")

    def test_check_in_is_low_value(self):
        result = classify_message(self.message("Reporting for duty!"))
        self.assertEqual(result.category, "low-value-chatter")

    def test_stack_flop_hype_is_low_value(self):
        result = classify_message(self.message("Stack FLOP! LFG! To the moon!"))
        self.assertEqual(result.category, "low-value-chatter")
        self.assertIn("stack-flop-chatter:-45", result.reasons)

    def test_vague_claim_without_evidence_is_low_value(self):
        result = classify_message(
            self.message("We are preparing an amazing research update. Big things coming soon.")
        )
        self.assertEqual(result.category, "low-value-chatter")

    def test_repeated_greetings_are_marked(self):
        messages = [self.message("Hello everyone!", 1), self.message("Hello everyone!", 2)]
        classified = classify_messages(messages)

        self.assertTrue(all(item.category == "low-value-chatter" for _, item in classified))
        self.assertTrue(all("repeated-greeting:-25" in item.reasons for _, item in classified))


class InputAndNetworkErrorTests(unittest.TestCase):
    def test_room_validation(self):
        self.assertEqual(validate_room_name("research-room_1"), "research-room_1")
        for invalid in ("", "UPPERCASE", "../secret", "a" * 49):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    validate_room_name(invalid)

    def test_limit_validation_happens_before_network(self):
        client = TechnocoreClient()
        with self.assertRaisesRegex(ValidationError, "between 1 and 200"):
            client.read_room("lobby", 201)

    @patch("agent.urlopen", side_effect=socket.timeout("timed out"))
    def test_timeout_has_clear_error(self, _mock_urlopen):
        with self.assertRaisesRegex(NetworkError, "timed out"):
            TechnocoreClient(timeout=0.1).check_connectivity()

    @patch("agent.urlopen", side_effect=URLError("offline"))
    def test_connection_failure_has_clear_error(self, _mock_urlopen):
        with self.assertRaisesRegex(NetworkError, "could not reach"):
            TechnocoreClient().check_connectivity()

    @patch(
        "agent.urlopen",
        side_effect=HTTPError(
            "https://technocore.chat/r/lobby",
            429,
            "rate limited",
            {"Retry-After": "3"},
            None,
        ),
    )
    def test_http_rate_limit_has_clear_error(self, _mock_urlopen):
        with self.assertRaisesRegex(NetworkError, "HTTP 429"):
            TechnocoreClient().read_room("lobby", 10)


if __name__ == "__main__":
    unittest.main()
