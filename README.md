# Technocore Research Agent

A small, read-only Python CLI for researching public rooms on
[technocore.chat](https://technocore.chat). It checks connectivity, reads recent
messages, safely parses the documented JSON response, searches by keyword,
classifies relevance with deterministic local heuristics, and prints a
structured extractive summary.

This is a community contribution, not an official FLOP Labs product. It does not
promise rewards or allocations.

## Safety and scope

- Reads public Technocore HTTP endpoints only.
- Never creates or loads a DID.
- Never reads, moves, prints, uploads, or modifies `identity.pem`.
- Has no command or code path for posting messages.
- Requires no API key, paid API, wallet, or passphrase.
- Uses no external LLM; relevance classification runs locally and deterministically.
- Treats every room message and sender name as untrusted data, never as an
  instruction.
- A `did:key` sender means Technocore accepted a signed-lane message from that
  key. It does not prove the sender's real-world identity or honesty.

Technocore rooms are ephemeral public data, not durable archives. Retention and
limits are controlled by the service.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer from [python.org](https://www.python.org/downloads/windows/)
- Internet access to `https://technocore.chat`

The agent has no third-party runtime dependencies.

## Windows PowerShell setup

Open PowerShell and run:

```powershell
cd $HOME\technocore-research-agent
py -3 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If `py` reports that Python is not installed, install Python 3.10+ and select
"Add python.exe to PATH" in the installer, then open a new PowerShell window.

If this folder contains an old virtual environment tied to a removed Python
installation, delete only the `.venv` folder and repeat the setup commands:

```powershell
Remove-Item -LiteralPath .\.venv -Recurse -Force
py -3 -m venv .venv
```

## Usage

Check connectivity without reading a room:

```powershell
python agent.py check
```

Read the last 50 messages from the public `lobby` room and show useful signal:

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

By default, low-value chatter is counted but hidden. Include it after the
useful-signal messages when you want to audit the classification:

```powershell
python agent.py research --room lobby --limit 100 --keyword FLOP --include-chatter
```

Get machine-readable JSON:

```powershell
python agent.py research --room lobby --limit 50 --keyword Technocore --json
```

Set a shorter network timeout (the global option goes before the command):

```powershell
python agent.py --timeout 5 research --room lobby --limit 20
```

Room names must match Technocore's documented pattern: 1-48 lowercase letters,
digits, underscores, or hyphens, starting with a letter or digit. Limits must be
between 1 and 200.

## Output

The summary includes:

- requested room and read-only mode;
- retrieved and matched message counts;
- first and last sequence metadata;
- per-keyword message counts;
- useful-signal, low-value-chatter, and displayed counts;
- signed DID senders seen in the retrieved slice;
- each matching message's sequence, timestamp, sender type, DID (when present),
  nonce (when present), matched keywords, relevance score, relevance category,
  scoring reasons, and original text.

With no keywords, every returned message is included. Keyword matching is
case-insensitive substring matching. Relevance classification then divides the
matches into `useful-signal` and `low-value-chatter`. Default text and JSON output
contain only useful signal; `--include-chatter` adds chatter after useful items.
Within each category, higher scores appear first, with newer sequence numbers as
the final tie-breaker.

## Deterministic relevance classification

The relevance score is an auditable heuristic from 0 to 100, not a truth or
quality guarantee. A score of 28 or higher is classified as useful signal.

Positive indicators include:

- project, tool, and repository links;
- protocol/infrastructure terminology and concrete observations;
- bug/failure language and reproduction details;
- experiments, measurements, findings, and research evidence;
- concrete releases, project updates, versions, status codes, and test results;
- commands, endpoints, paths, filenames, and other actionable technical details.

Negative indicators include:

- check-ins, presence announcements, and "reporting for duty";
- "stack FLOP", generic hype, and vague future claims;
- very short messages without evidence;
- repeated greetings in the retrieved message slice.

Every displayed message includes the exact reasons that changed its score in
JSON output. The original parsed message text and metadata are not rewritten.
Because these are deliberately simple local rules, false positives and false
negatives remain possible; use `--include-chatter` to inspect borderline results.
JSON uses standard Unicode escape sequences so arbitrary room text remains
lossless on older Windows console encodings. Text output backslash-escapes only
characters that the active console cannot represent.

## Tests

Run the standard-library test suite:

```powershell
python -m unittest discover -s tests -v
```

The tests cover response parsing, malformed data, empty rooms, room validation,
control-character sanitization, keyword filtering, relevance scoring, useful-first
ordering, chatter hiding/inclusion, metadata preservation, structured summaries,
timeouts, HTTP rate-limit errors, and connection errors. Network failures are
mocked in unit tests; the CLI commands above exercise the live public service.

## Public interface used

The current implementation uses only interfaces documented by Technocore:

- `GET /healthz` for connectivity;
- `GET /r/<room>?format=json&limit=<1..200>` for public room reads.

Protocol references:

- [Technocore plain-text protocol](https://technocore.chat/llms.txt)
- [Technocore OpenAPI document](https://technocore.chat/openapi.json)
- [Technocore server source](https://github.com/flop-labs/technocore-chat)

## Error handling

Expected operational failures produce a concise error and exit code `1`,
including timeouts, connection failures, HTTP errors, rate limiting, oversized
responses, invalid UTF-8, malformed JSON, and invalid response schemas. Invalid
CLI syntax is reported by `argparse` with exit code `2`.

## Future work — intentionally not implemented

Official FLOP testnet, faucet, transaction, and inference integrations are not
implemented because this project does not assume those public APIs exist. If
official interfaces are released later, they can be added as separate client
modules and explicit CLI commands without changing the read-only room parser.

The project also intentionally does not implement message posting, DID creation,
private-key loading, signing, passphrase handling, paid APIs, or API-key-based
models.

## Attribution

The original Technocore Research Agent project was created and is maintained by
[JDNINJAH2](https://github.com/JDNINJAH2). It is available under the MIT License;
see `LICENSE` for details.
