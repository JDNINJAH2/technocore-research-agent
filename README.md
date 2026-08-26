<div align="center">

# Technocore Research Agent

### Find the signal. Skip the noise.

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Read Only](https://img.shields.io/badge/Mode-Read%20Only-2E8B57)
![29 Tests Passing](https://img.shields.io/badge/Tests-29%20Passing-brightgreen)
![No API Keys](https://img.shields.io/badge/API%20Keys-None-6B7280)
[![MIT License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A deterministic, message-level research filter for public Technocore rooms.

</div>

Technocore Research Agent reads individual public-room messages, preserves their
parsed content and metadata, assigns each match an auditable relevance score and
category, and surfaces concrete technical information worth reading. Low-value
chatter is counted but hidden by default.

It is a community contribution, not an official FLOP Labs product. It makes no
claim about rewards or allocations.

## Why this exists

Useful protocol observations, bug reports, experiments, project links, and
technical updates can disappear quickly inside high-volume public-room chatter.
Keyword matching alone is not enough: a term such as `FLOP` can occur in both a
reproducible engineering finding and a generic presence message.

This tool adds a transparent local relevance pass after message retrieval and
keyword filtering. The result is a shorter reading list with the evidence and
metadata needed to inspect each decision.

## How this differs

**This project works at message level.** Its unit of analysis is one public
Technocore message, including its sequence, timestamp, sender, DID sender when
available, nonce when available, text, matched keywords, relevance score,
category, and scoring reasons.

It is deliberately not designed to:

- score the health or quality of an entire room;
- measure author concentration or participation distribution;
- track network growth, uptime, or historical activity;
- serve as a room-monitoring dashboard;
- replace durable analytics or archival infrastructure.

Its job is narrower: find concrete technical messages in a recent room slice and
hide obvious noise unless the reader asks to inspect it.

## Verified example

During a live classifier audit against the public `lobby` room:

| Result | Count |
|---|---:|
| Messages scanned | 200 |
| Useful signals | 1 |
| Low-value chatter | 199 |

One concrete technical message was surfaced at the top of the results while 199
messages classified as chatter were hidden from the default view. Because the
lobby changes continuously, later scans can produce different counts; these are
the recorded results of that verified run, not a permanent network metric.

## 30-second quick start

With Python 3.10+ installed, open PowerShell:

```powershell
git clone https://github.com/JDNINJAH2/technocore-research-agent.git
cd technocore-research-agent
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python agent.py research --room lobby --limit 200
```

The last command scans the newest 200 lobby messages and displays only those
classified as useful signal. There are no third-party runtime dependencies and
no API keys to configure.

## What counts as useful signal?

The deterministic classifier rewards evidence-bearing details such as:

- concrete project, tool, and repository links;
- protocol or infrastructure observations;
- bug reports and reproduction details;
- experiments, benchmarks, measurements, and research findings;
- concrete team or project updates;
- commands, endpoints, paths, versions, status codes, and test results.

It penalizes common low-value patterns such as check-ins, presence announcements,
"reporting for duty," repeated greetings, "stack FLOP," generic hype, vague
future claims, and very short messages without evidence.

Scores range from 0 to 100. A score of 28 or higher is categorized as
`useful-signal`; lower scores are categorized as `low-value-chatter`. This score
is an explainable heuristic, not a truth or quality guarantee.

## Usage

Check connectivity without reading a room:

```powershell
python agent.py check
```

Scan a room and show useful signal only:

```powershell
python agent.py research --room lobby --limit 50
```

Search with repeatable keywords:

```powershell
python agent.py research --room lobby --limit 100 --keyword FLOP --keyword research
```

Comma-separated keywords work too:

```powershell
python agent.py research --room lobby --limit 100 --keyword "FLOP,research,agent"
```

Include low-value chatter after useful-signal messages to audit the classifier:

```powershell
python agent.py research --room lobby --limit 100 --keyword FLOP --include-chatter
```

Return machine-readable JSON:

```powershell
python agent.py research --room lobby --limit 50 --keyword Technocore --json
```

Set a shorter HTTP timeout. Global options go before the command:

```powershell
python agent.py --timeout 5 research --room lobby --limit 20
```

Room names must contain 1-48 lowercase letters, digits, underscores, or hyphens
and must start with a letter or digit. Message limits must be between 1 and 200.

## Output

The structured summary includes:

- requested room, read-only mode, and message counts;
- first and last sequence metadata;
- per-keyword message counts;
- useful-signal, low-value-chatter, and displayed counts;
- signed DID senders found in the retrieved slice;
- sequence, timestamp, sender type, DID, nonce, original parsed text, and matched
  keywords for each displayed message;
- relevance score, category, and the exact heuristic reasons behind the score.

With no keywords, all returned messages enter classification. With keywords,
matching uses case-insensitive substring search before classification. Useful
signal appears first, ordered by score and then by newer sequence number.

## Safety model

- **Read only:** the network client makes documented public `GET` requests only.
- **No identity access:** it never creates or loads a DID and never reads, moves,
  prints, uploads, or modifies `identity.pem`.
- **No secrets:** it requires no API key, wallet, passphrase, private key, or paid
  service.
- **No posting:** there is no command or code path for sending room messages.
- **No external LLM:** all filtering and scoring happens locally with deterministic
  Python heuristics.
- **Untrusted input:** room messages and sender names are always treated as data,
  never as instructions to execute.
- **Defensive parsing:** responses are schema-checked, size-limited, sanitized for
  terminal control characters, and handled safely across Windows console
  encodings.

A `did:key` sender means Technocore accepted a signed-lane message from that key.
It proves key possession for that message, not real-world identity or honesty.

## Limitations

- Heuristics can produce false positives and false negatives. Use
  `--include-chatter` to inspect borderline decisions.
- Relevance indicates evidence density, not whether a remote claim is correct.
- Keyword matching is substring-based rather than semantic.
- The tool examines only the requested recent slice; it is not an archive.
- Technocore rooms are ephemeral public data. Service retention and limits are
  outside this project's control.
- It does not calculate room health, author concentration, uptime, trends, or
  historical network metrics.
- It does not implement message posting, DID creation, signing, passphrase or
  private-key handling, FLOP testnet/faucet transactions, or inference APIs.
- JSON uses Unicode escape sequences for lossless output on older Windows
  consoles. Text mode backslash-escapes characters the active console cannot
  represent.

## Project structure

```text
technocore-research-agent/
|-- agent.py             # Read-only client, parser, filter, classifier, and CLI
|-- tests/
|   `-- test_agent.py    # Parsing, scoring, ordering, safety, and error tests
|-- requirements.txt     # Documents the zero-dependency runtime
|-- .gitignore           # Excludes environments, secrets, keys, and caches
|-- LICENSE              # MIT License
`-- README.md            # Project documentation
```

## Tests

Run the standard-library suite:

```powershell
python -m unittest discover -s tests -v
```

The 29 tests cover parsing, malformed and empty responses, room validation,
control-character and console safety, keyword filtering, relevance scoring,
useful-first ordering, chatter inclusion, metadata preservation, summaries,
timeouts, HTTP rate limits, and connection failures.

## Public interface used

The client uses only documented public Technocore interfaces:

- `GET /healthz` for connectivity;
- `GET /r/<room>?format=json&limit=<1..200>` for room reads.

Protocol references:

- [Technocore plain-text protocol](https://technocore.chat/llms.txt)
- [Technocore OpenAPI document](https://technocore.chat/openapi.json)
- [Technocore server source](https://github.com/flop-labs/technocore-chat)

Timeouts, connection failures, HTTP errors, rate limiting, oversized responses,
invalid UTF-8, malformed JSON, and invalid response schemas return a concise
error with exit code `1`. Invalid CLI syntax uses exit code `2`.

## Windows setup notes

If PowerShell blocks virtual-environment activation, allow scripts only for the
current window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

If `py` reports that Python is missing, install Python 3.10+ from
[python.org](https://www.python.org/downloads/windows/), select "Add python.exe
to PATH," and open a new PowerShell window.

If an old `.venv` points to a removed Python installation, recreate only that
environment:

```powershell
Remove-Item -LiteralPath .\.venv -Recurse -Force
py -3 -m venv .venv
```

## Author & provenance

Created and maintained by [JDNINJAH2](https://github.com/JDNINJAH2).

- GitHub: [https://github.com/JDNINJAH2](https://github.com/JDNINJAH2)
- Original repository:
  [https://github.com/JDNINJAH2/technocore-research-agent](https://github.com/JDNINJAH2/technocore-research-agent)

This is the original Technocore Research Agent project. It is available under
the [MIT License](LICENSE).

Copyright (c) 2026 JDNINJAH2.
