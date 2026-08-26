"""Read-only CLI research agent for the public Technocore message bus."""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_BASE_URL = "https://technocore.chat"
DEFAULT_ROOM = "lobby"
DEFAULT_LIMIT = 50
DEFAULT_TIMEOUT = 10.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
USER_AGENT = "Technocore-Research-Agent/1.0 (+read-only)"

ROOM_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
DID_PATTERN = re.compile(r"^did:key:z6Mk[1-9A-HJ-NP-Za-km-z]{44}$")
URL_PATTERN = re.compile(r"https?://[^\s<>\]\[()]+", re.IGNORECASE)
REPOSITORY_URL_PATTERN = re.compile(
    r"https?://(?:www\.)?(?:github\.com|gitlab\.com|codeberg\.org)/[^\s/]+/[^\s<>\]\[()]+",
    re.IGNORECASE,
)
PROTOCOL_PATTERN = re.compile(
    r"\b(?:api|client|cursor|did:key|ed25519|endpoint|http|infrastructure|json|latency|"
    r"nonce|openapi|protocol|rate[ -]?limit|request|response|room|sdk|sequence|server|"
    r"signature|timeout)\b",
    re.IGNORECASE,
)
BUG_PATTERN = re.compile(
    r"\b(?:bug|broken|error|fails?|failure|issue|regression|reproduc(?:e|ed|ible)|"
    r"unexpected)\b",
    re.IGNORECASE,
)
FINDING_PATTERN = re.compile(
    r"\b(?:analysis|benchmark|dataset|experiment|finding|measured|observed|research|"
    r"result|sampled|tested)\b",
    re.IGNORECASE,
)
PROJECT_PATTERN = re.compile(
    r"\b(?:added|fixed|implemented|library|package|project|prototype|published|release[ds]?|"
    r"repository|repo|shipped|team|tool(?:ing)?|updated)\b",
    re.IGNORECASE,
)
ACTIONABLE_PATTERN = re.compile(
    r"(?:\b(?:curl|pip|python|pytest|unittest)\b|\b(?:GET|POST|PUT|DELETE|PATCH)\s+/|"
    r"--[a-z][a-z0-9-]*|/[a-z0-9][a-z0-9_./{}?-]*|\b[a-z0-9_-]+\.(?:json|md|py|toml|yaml|yml)\b)",
    re.IGNORECASE,
)
CONCRETE_DETAIL_PATTERN = re.compile(
    r"(?:\bHTTP\s*[1-5][0-9]{2}\b|\b[1-5][0-9]{2}\b|\bv?\d+\.\d+(?:\.\d+)?\b|"
    r"\b\d+(?:\.\d+)?\s*(?:ms|seconds?|minutes?|bytes?|kb|mb|gb|%)\b|"
    r"\b\d+/\d+\b)",
    re.IGNORECASE,
)
CHECKIN_PATTERN = re.compile(
    r"\b(?:checking in|check-in|reporting for duty|agent (?:is )?(?:active|online)|"
    r"presence (?:check|ping)|still here|standing by|node active)\b",
    re.IGNORECASE,
)
STACK_FLOP_PATTERN = re.compile(r"\bstack(?:ing)?\s+\$?flop\b", re.IGNORECASE)
HYPE_PATTERN = re.compile(
    r"\b(?:amazing|bullish|game[ -]?changer|greatest|hype|lfg|moon|revolutionary|"
    r"to the moon|unstoppable|wagmi)\b",
    re.IGNORECASE,
)
VAGUE_PATTERN = re.compile(
    r"\b(?:agentic economy|big things coming|building the future|ecosystem (?:is )?(?:growing|"
    r"strong)|future is bright|preparing|soon|watch this space|will be huge)\b",
    re.IGNORECASE,
)
GREETING_ONLY_PATTERN = re.compile(
    r"^\s*(?:gm|gn|hello|hello all|hello everyone|hey|hi|ping|present|online|"
    r"reporting for duty)[!.? ]*$",
    re.IGNORECASE,
)
USEFUL_SIGNAL_THRESHOLD = 28


class AgentError(Exception):
    """Base class for errors that can be shown safely to CLI users."""


class ValidationError(AgentError):
    """Raised when local input is invalid."""


class NetworkError(AgentError):
    """Raised when the public Technocore service cannot be reached."""


class ResponseFormatError(AgentError):
    """Raised when a response is not valid according to the public schema."""


@dataclass(frozen=True)
class Message:
    """A validated, terminal-safe Technocore room message."""

    seq: int
    timestamp: str
    sender: str
    text: str
    nonce: int | None = None

    @property
    def did_sender(self) -> str | None:
        """Return the full DID only when the sender matches the signed-lane format."""

        return self.sender if DID_PATTERN.fullmatch(self.sender) else None

    @property
    def sender_type(self) -> str:
        """Describe whether Technocore reports a DID or a self-asserted nickname."""

        return "did:key" if self.did_sender else "nickname"


@dataclass(frozen=True)
class RoomSnapshot:
    """A validated response from the public room read endpoint."""

    room: str
    server_count: int
    first_seq: int | None
    last_seq: int
    messages: tuple[Message, ...]


@dataclass(frozen=True)
class Relevance:
    """Auditable result from deterministic local relevance heuristics."""

    score: int
    category: str
    reasons: tuple[str, ...]


def sanitize_untrusted_text(value: str) -> str:
    """Neutralize control/format characters before displaying remote text.

    Technocore already performs a single-line sweep. This local defense also
    prevents terminal control sequences if an upstream or intermediary ever
    returns data outside that contract.
    """

    return "".join(" " if unicodedata.category(char).startswith("C") else char for char in value)


def stream_safe_text(value: str, stream: Any) -> str:
    """Escape characters unsupported by a Windows console without losing data."""

    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        return value.encode(encoding, errors="backslashreplace").decode(encoding)
    except LookupError:
        return value.encode("utf-8", errors="backslashreplace").decode("utf-8")


def print_stream_safe(value: str, stream: Any = sys.stdout) -> None:
    """Print remote-data-bearing output without console encoding crashes."""

    print(stream_safe_text(value, stream), file=stream)


def validate_room_name(room: str) -> str:
    """Validate a room name using the service's documented grammar."""

    if not ROOM_PATTERN.fullmatch(room):
        raise ValidationError(
            "room must match ^[a-z0-9][a-z0-9_-]{0,47}$ "
            "(lowercase letters, digits, underscores, and hyphens)"
        )
    return room


def normalize_keywords(raw_keywords: Iterable[str]) -> list[str]:
    """Split comma-separated keyword arguments, trim, and deduplicate them."""

    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_keywords:
        for part in raw.split(","):
            keyword = sanitize_untrusted_text(part).strip()
            folded = keyword.casefold()
            if keyword and folded not in seen:
                seen.add(folded)
                normalized.append(keyword)
    return normalized


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _required_string(item: dict[str, Any], field: str, index: int) -> str:
    value = item.get(field)
    if not isinstance(value, str):
        raise ResponseFormatError(f"message {index} has invalid or missing {field!r}")
    return sanitize_untrusted_text(value)


def parse_room_response(payload: str | bytes, expected_room: str | None = None) -> RoomSnapshot:
    """Parse and validate a Technocore ``format=json`` room response."""

    if isinstance(payload, bytes):
        try:
            payload = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ResponseFormatError("response is not valid UTF-8") from exc

    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ResponseFormatError("response is not valid JSON") from exc

    if not isinstance(data, dict):
        raise ResponseFormatError("response root must be a JSON object")

    room = data.get("room")
    count = data.get("count")
    first_seq = data.get("first_seq")
    last_seq = data.get("last_seq")
    raw_messages = data.get("messages")

    if not isinstance(room, str) or not ROOM_PATTERN.fullmatch(room):
        raise ResponseFormatError("response has an invalid or missing room")
    if expected_room is not None and room != expected_room:
        raise ResponseFormatError(
            f"response room {room!r} does not match requested room {expected_room!r}"
        )
    if not _is_int(count) or count < 0:
        raise ResponseFormatError("response has an invalid or missing count")
    if first_seq is not None and (not _is_int(first_seq) or first_seq < 1):
        raise ResponseFormatError("response has an invalid first_seq")
    if not _is_int(last_seq) or last_seq < 0:
        raise ResponseFormatError("response has an invalid or missing last_seq")
    if not isinstance(raw_messages, list):
        raise ResponseFormatError("response has an invalid or missing messages array")

    messages: list[Message] = []
    previous_seq = 0
    for index, item in enumerate(raw_messages):
        if not isinstance(item, dict):
            raise ResponseFormatError(f"message {index} must be a JSON object")

        seq = item.get("seq")
        nonce = item.get("nonce")
        if not _is_int(seq) or seq < 1:
            raise ResponseFormatError(f"message {index} has an invalid or missing seq")
        if seq <= previous_seq:
            raise ResponseFormatError("message sequence numbers must be strictly increasing")
        if nonce is not None and (not _is_int(nonce) or nonce < 0):
            raise ResponseFormatError(f"message {index} has an invalid nonce")

        timestamp = _required_string(item, "ts", index)
        sender = _required_string(item, "from", index)
        text = _required_string(item, "text", index)
        if not timestamp:
            raise ResponseFormatError(f"message {index} has an empty timestamp")
        if len(text) > 4096:
            raise ResponseFormatError(f"message {index} exceeds the 4096-character limit")

        messages.append(
            Message(seq=seq, timestamp=timestamp, sender=sender, text=text, nonce=nonce)
        )
        previous_seq = seq

    if messages:
        if first_seq is not None and first_seq != messages[0].seq:
            raise ResponseFormatError("first_seq does not match the first returned message")
        if last_seq < messages[-1].seq:
            raise ResponseFormatError("last_seq is older than the last returned message")
    elif first_seq is not None:
        raise ResponseFormatError("first_seq must be null when no messages are returned")

    return RoomSnapshot(
        room=room,
        server_count=count,
        first_seq=first_seq,
        last_seq=last_seq,
        messages=tuple(messages),
    )


def keyword_matches(message: Message, keywords: Sequence[str]) -> list[str]:
    """Return configured keywords found in message text, case-insensitively."""

    folded_text = message.text.casefold()
    return [keyword for keyword in keywords if keyword.casefold() in folded_text]


def filter_messages(messages: Iterable[Message], keywords: Sequence[str]) -> list[Message]:
    """Filter messages by any keyword; with no keywords, return every message."""

    message_list = list(messages)
    if not keywords:
        return message_list
    return [message for message in message_list if keyword_matches(message, keywords)]


def _normalized_repetition_key(text: str) -> str:
    """Normalize superficial punctuation/spacing for duplicate chatter detection."""

    return " ".join(re.findall(r"[a-z0-9$]+", text.casefold()))


def classify_message(message: Message, repeated_greeting: bool = False) -> Relevance:
    """Classify one message with deterministic, explainable local heuristics.

    The score measures evidence density, not truth. Remote claims remain
    untrusted even when classified as useful signal.
    """

    text = message.text
    score = 0
    reasons: list[str] = []

    has_url = bool(URL_PATTERN.search(text))
    has_repository = bool(REPOSITORY_URL_PATTERN.search(text))
    protocol_terms = {match.group(0).casefold() for match in PROTOCOL_PATTERN.finditer(text)}
    has_bug = bool(BUG_PATTERN.search(text))
    has_finding = bool(FINDING_PATTERN.search(text))
    has_project = bool(PROJECT_PATTERN.search(text))
    has_actionable = bool(ACTIONABLE_PATTERN.search(text))
    has_concrete_detail = bool(CONCRETE_DETAIL_PATTERN.search(text))

    if has_url:
        score += 20
        reasons.append("contains-link:+20")
    if has_repository:
        score += 25
        reasons.append("project-or-repository-link:+25")
    if len(protocol_terms) >= 2:
        protocol_points = min(24, 8 + (len(protocol_terms) * 3))
        score += protocol_points
        reasons.append(f"protocol-or-infrastructure-detail:+{protocol_points}")
    elif protocol_terms:
        score += 6
        reasons.append("technical-term:+6")
    if has_bug:
        score += 18
        reasons.append("bug-or-failure-report:+18")
    if has_finding:
        score += 12
        reasons.append("experiment-or-research-language:+12")
    if has_project:
        score += 12
        reasons.append("project-or-team-update:+12")
    if has_actionable:
        score += 18
        reasons.append("actionable-command-endpoint-or-file:+18")
    if has_concrete_detail:
        score += 12
        reasons.append("concrete-version-status-or-measurement:+12")
    if len(text) >= 120:
        score += 5
        reasons.append("substantive-length:+5")

    if GREETING_ONLY_PATTERN.fullmatch(text):
        score -= 45
        reasons.append("greeting-or-presence-only:-45")
    if CHECKIN_PATTERN.search(text):
        score -= 35
        reasons.append("check-in-or-presence-message:-35")
    if STACK_FLOP_PATTERN.search(text):
        score -= 45
        reasons.append("stack-flop-chatter:-45")
    if HYPE_PATTERN.search(text):
        score -= 25
        reasons.append("generic-hype:-25")
    if VAGUE_PATTERN.search(text):
        score -= 18
        reasons.append("vague-or-future-claim:-18")
    if len(text.strip()) < 45 and not has_url:
        score -= 10
        reasons.append("very-short-without-evidence:-10")
    if repeated_greeting:
        score -= 25
        reasons.append("repeated-greeting:-25")

    score = max(0, min(100, score))
    category = "useful-signal" if score >= USEFUL_SIGNAL_THRESHOLD else "low-value-chatter"
    if not reasons:
        reasons.append("no-strong-signal-or-chatter-indicators:0")
    return Relevance(score=score, category=category, reasons=tuple(reasons))


def classify_messages(messages: Sequence[Message]) -> list[tuple[Message, Relevance]]:
    """Classify a batch, including deterministic repeated-greeting detection."""

    repetition_counts = Counter(_normalized_repetition_key(message.text) for message in messages)
    classified: list[tuple[Message, Relevance]] = []
    for message in messages:
        key = _normalized_repetition_key(message.text)
        repeated_greeting = repetition_counts[key] > 1 and bool(
            GREETING_ONLY_PATTERN.fullmatch(message.text) or CHECKIN_PATTERN.search(message.text)
        )
        classified.append((message, classify_message(message, repeated_greeting)))
    return classified


def build_summary(
    snapshot: RoomSnapshot,
    keywords: Sequence[str],
    requested_limit: int,
    include_chatter: bool = False,
) -> dict[str, Any]:
    """Build a deterministic, extractive research summary without an LLM."""

    matches = filter_messages(snapshot.messages, keywords)
    classified = classify_messages(matches)
    classified.sort(
        key=lambda item: (
            item[1].category != "useful-signal",
            -item[1].score,
            -item[0].seq,
        )
    )
    useful_count = sum(result.category == "useful-signal" for _, result in classified)
    chatter_count = len(classified) - useful_count
    displayed = (
        classified
        if include_chatter
        else [item for item in classified if item[1].category == "useful-signal"]
    )
    keyword_counts = {
        keyword: sum(keyword in keyword_matches(message, keywords) for message in snapshot.messages)
        for keyword in keywords
    }
    sender_counts = Counter(message.sender for message in matches)
    did_senders = sorted({message.sender for message in snapshot.messages if message.did_sender})

    notices: list[str] = []
    if not snapshot.messages:
        notices.append("The room returned no messages.")
    elif keywords and not matches:
        notices.append("No returned messages matched the configured keywords.")
    elif matches and not useful_count:
        notices.append("Matched messages were classified as low-value chatter.")
    if chatter_count and not include_chatter:
        notices.append(
            f"Hidden low-value chatter: {chatter_count}. Use --include-chatter to display it."
        )

    return {
        "source": DEFAULT_BASE_URL,
        "mode": "read-only",
        "room": snapshot.room,
        "requested_limit": requested_limit,
        "retrieved_count": len(snapshot.messages),
        "server_count": snapshot.server_count,
        "sequence": {
            "first_returned": snapshot.messages[0].seq if snapshot.messages else None,
            "last_returned": snapshot.messages[-1].seq if snapshot.messages else None,
            "server_first_seq": snapshot.first_seq,
            "server_last_seq": snapshot.last_seq,
        },
        "keywords": list(keywords),
        "keyword_counts": keyword_counts,
        "matched_count": len(matches),
        "useful_signal_count": useful_count,
        "low_value_chatter_count": chatter_count,
        "include_chatter": include_chatter,
        "displayed_count": len(displayed),
        "relevance_threshold": USEFUL_SIGNAL_THRESHOLD,
        "matched_sender_counts": dict(sorted(sender_counts.items())),
        "signed_did_senders": did_senders,
        "notices": notices,
        "messages": [
            {
                "seq": message.seq,
                "timestamp": message.timestamp,
                "sender": message.sender,
                "sender_type": message.sender_type,
                "did_sender": message.did_sender,
                "nonce": message.nonce,
                "matched_keywords": keyword_matches(message, keywords),
                "relevance_score": relevance.score,
                "category": relevance.category,
                "relevance_reasons": list(relevance.reasons),
                "text": message.text,
            }
            for message, relevance in displayed
        ],
    }


class TechnocoreClient:
    """Minimal read-only client for documented public Technocore endpoints."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, timeout: float = DEFAULT_TIMEOUT):
        if timeout <= 0:
            raise ValidationError("timeout must be greater than zero")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str) -> tuple[int, str]:
        request = Request(
            f"{self.base_url}{path}",
            headers={"Accept": "application/json, text/plain", "User-Agent": USER_AGENT},
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ResponseFormatError(
                        f"response exceeded the {MAX_RESPONSE_BYTES}-byte safety limit"
                    )
                try:
                    body = raw.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ResponseFormatError("response is not valid UTF-8") from exc
                return response.status, body
        except HTTPError as exc:
            try:
                detail = sanitize_untrusted_text(exc.read(1024).decode("utf-8", errors="replace")).strip()
            except OSError:
                detail = ""
            message = f"Technocore returned HTTP {exc.code}"
            if detail:
                message += f": {detail}"
            if exc.code == 429 and exc.headers.get("Retry-After"):
                message += f" (retry after {exc.headers['Retry-After']} seconds)"
            raise NetworkError(message) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise NetworkError(f"request timed out after {self.timeout:g} seconds") from exc
        except URLError as exc:
            reason = sanitize_untrusted_text(str(exc.reason))
            raise NetworkError(f"could not reach Technocore: {reason}") from exc
        except OSError as exc:
            raise NetworkError(f"network request failed: {sanitize_untrusted_text(str(exc))}") from exc

    def check_connectivity(self) -> dict[str, Any]:
        """Check the documented, never-rate-limited health endpoint."""

        status, body = self._get("/healthz")
        return {
            "connected": status == 200,
            "endpoint": f"{self.base_url}/healthz",
            "http_status": status,
            "response": sanitize_untrusted_text(body).strip()[:200],
        }

    def read_room(self, room: str, limit: int) -> RoomSnapshot:
        """Read a public room through the documented JSON interface."""

        validate_room_name(room)
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200")
        query = urlencode({"format": "json", "limit": limit})
        _, body = self._get(f"/r/{room}?{query}")
        return parse_room_response(body, expected_room=room)


def render_text_summary(summary: dict[str, Any]) -> str:
    """Render the structured result as readable terminal text."""

    sequence = summary["sequence"]
    keywords = ", ".join(summary["keywords"]) if summary["keywords"] else "(none; showing all)"
    lines = [
        "Technocore research summary",
        f"Room: {summary['room']}",
        f"Mode: {summary['mode']}",
        f"Messages retrieved: {summary['retrieved_count']}",
        f"Messages matched: {summary['matched_count']}",
        f"Useful signal: {summary['useful_signal_count']}",
        f"Low-value chatter: {summary['low_value_chatter_count']}",
        f"Messages displayed: {summary['displayed_count']}",
        f"Keywords: {keywords}",
        (
            "Sequence: "
            f"{sequence['first_returned'] if sequence['first_returned'] is not None else '-'}"
            f"..{sequence['last_returned'] if sequence['last_returned'] is not None else '-'}"
        ),
        f"Signed DID senders in retrieved data: {len(summary['signed_did_senders'])}",
    ]

    if summary["keyword_counts"]:
        counts = ", ".join(
            f"{keyword}={count}" for keyword, count in summary["keyword_counts"].items()
        )
        lines.append(f"Keyword message counts: {counts}")

    for notice in summary["notices"]:
        lines.append(f"Notice: {notice}")

    if summary["messages"]:
        lines.append("")
        lines.append("Classified messages, useful signal first (remote text is untrusted data):")
    for message in summary["messages"]:
        identity = message["did_sender"] or f"~{message['sender']} (self-asserted)"
        lines.append(
            f"[{message['category']} score={message['relevance_score']}] "
            f"[{message['seq']}] {message['timestamp']} | {identity} | {message['text']}"
        )

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only research CLI for public Technocore rooms."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds (default: {DEFAULT_TIMEOUT:g})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser("check", help="check Technocore connectivity")
    check_parser.add_argument("--json", action="store_true", help="print JSON output")

    research_parser = subparsers.add_parser(
        "research", help="read, search, and summarize a public room"
    )
    research_parser.add_argument(
        "--room", default=DEFAULT_ROOM, help=f"public room name (default: {DEFAULT_ROOM})"
    )
    research_parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"number of recent messages, 1-200 (default: {DEFAULT_LIMIT})",
    )
    research_parser.add_argument(
        "-k",
        "--keyword",
        action="append",
        default=[],
        help="keyword to match; repeat the option or use commas",
    )
    research_parser.add_argument(
        "--include-chatter",
        action="store_true",
        help="include low-value chatter after useful-signal messages",
    )
    research_parser.add_argument("--json", action="store_true", help="print structured JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        client = TechnocoreClient(timeout=args.timeout)
        if args.command == "check":
            result = client.check_connectivity()
            if args.json:
                print(json.dumps(result, indent=2, ensure_ascii=True))
            else:
                print_stream_safe(
                    f"Connected to Technocore ({result['http_status']}): "
                    f"{result['response'] or 'healthy'}"
                )
            return 0

        keywords = normalize_keywords(args.keyword)
        snapshot = client.read_room(args.room, args.limit)
        summary = build_summary(snapshot, keywords, args.limit, args.include_chatter)
        if args.json:
            print(json.dumps(summary, indent=2, ensure_ascii=True))
        else:
            print_stream_safe(render_text_summary(summary))
        return 0
    except AgentError as exc:
        print_stream_safe(f"Error: {exc}", stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
