<p align="center"><img src="Saturn.png" width="25.5%" alt="Detail after Goya, with the graphic area softened"><img src="https://raw.githubusercontent.com/03x01/Kronos/10b262d8332ea5929c95b70ae59d48dac787a431/Kronos.png" width="57.6%" alt="Kronos, winged Titan with a scythe"><img src="Pottery.png" width="16.3%" alt="Kronos in black-figure pottery style"></p>

# Kronos · Shared memory for AI agents

**Developed by sigh**  ·  `v0.3.0`  ·  `Python 3.11+`  ·  `SQLite FTS5`  ·  `MCP over stdio`

[Quick start](#quick-start) · [Accounts & panel](#multiple-users-and-applications) · [Connect agents](#connect-agents) · [Agent rules](AGENT_RULES.md) · [Benchmarks](#benchmarks) · **[One-page report ↗](Kronos.pdf)**

One agent learns when backups run. A second asks about the snapshot schedule. A third corrects the time. Kronos lets all three work from the same local database, keeps the earlier answer in history, and rejects edits based on a superseded record.

| **1,024 / 1,024** | **12.4×** | **31 / 32** | **64 / 64** |
| :--- | :--- | :--- | :--- |
| Correct first matches across eight projects | Faster median on cached repeats | Correct first matches with hybrid search | Edits visible to another connection |

These are separate synthetic checks. [See the workloads and timings below.](#benchmarks)

## Why Kronos?

The name comes from the towering Cronos in *God of War* and his mythological namesake, [Kronos, king of the Titans](https://www.theoi.com/Titan/TitanKronos.html). The idea behind the project is much smaller. Give agents a shared place to keep what matters when a conversation ends. The central painting is AI-generated. A softened detail after Goya and a black-figure illustration flank it.

## What runs on your machine?

**Try the CLI with Python alone.** No GPU, hosted account, API key, or separate database service is required. Add the MCP server for agent access and the local model for semantic search.

| Setup | Direct requirements | Measured disk footprint |
| --- | --- | --- |
| CLI from source | Python 3.11+ with SQLite FTS5 | **42.2 KiB** of package Python source plus **6.5 KiB** panel HTML |
| Local storage | Python's bundled `sqlite3` | **40 KiB** empty, **388 KiB** with 1,024 short sample facts |
| MCP server | `mcp>=1.27,<2` | Depends on Python environment and installed dependencies |
| Optional semantic search | `numpy>=1.26`, `onnxruntime>=1.20`, `tokenizers>=0.20`, `usearch>=2.19,<3` | **86.9 MiB** for MiniLM ONNX weights and tokenizer |
| Build from source | `setuptools>=68` via pip | Build environment only |

These are file sizes, excluding Python, installed libraries, caches and temporary SQLite journals. The database example used short numbered service records. Longer text and revisions increase storage. The repository also includes artwork, documentation, tests and benchmark scripts. See [pyproject.toml](pyproject.toml) for package requirements.

## Quick start

Use Python 3.11 or later with SQLite FTS5. From a checkout, the local CLI needs only Python.

```sh
python -m kronos.cli --db demo.sqlite --wing lab "remember Backups | Nightly snapshots run at midnight."
python -m kronos.cli --db demo.sqlite --wing lab "recall snapshot schedule"
python -m kronos.cli --db demo.sqlite --wing lab "teach Backup check | Compare the latest timestamp with last night's schedule."
python -m kronos.cli --db demo.sqlite --wing lab "how backup check"
```

Use an absolute path outside the source tree for long-lived data. Back up with SQLite's backup API. Keep the database on the machine running the server.

## Multiple users and applications

**New in 0.3.0** · One account, one SQLite file per application. The existing `--db` workflow stays unchanged.

| Memory space | Trusted host API | Who gets the connection? |
| --- | --- | --- |
| Account | `hub.account(subject)` | Agents for one signed-in user |
| Harness | `hub.harness()` | Internal service jobs |
| Owner | `hub.owner()` | The operator's private assistant |

An account named `owner` still gets an ordinary account database. Each connection has its own search cache and optional vector indexes. An unfiltered recall searches only that database. **Wings organize projects within a database. They do not authorize access.**

### Bind the authenticated session

The harness signs users in. Take an immutable, non-recycled subject ID from its verified session. Namespace IDs by issuer if you accept more than one identity provider. Use a different app ID for each deployment sharing a root.

```python
from contextlib import closing
from kronos.accounts import MemoryHub

hub = MemoryHub("/srv/private/kronos", "workbench")

def recall_for_session(session, project, question):
    # The harness has already authenticated this session.
    with closing(hub.account(session.subject)) as memory:
        return memory.run("recall " + question, wing=project)
```

For MCP, the host launches a dedicated process per account. Pass the verified subject as a separate argument, never as shell input. Use opaque internal IDs because launch arguments can appear in process listings.

```sh
python -m kronos.server --root /srv/private/kronos --app workbench --account user_72
```

Replace `--account user_72` with `--harness` or `--owner` **only in trusted internal launchers**. Add `--read-only` for a search-only MCP client. Do not share a process across principals. End its session on logout. The tool accepts only `command`, `wing` and `room`. Never give users or model-generated commands control over the launcher, root, file paths or scope. Keep account IDs stable. Changing one opens a separate database.

### Embed the My memories panel

Mount this WSGI application at **`/memory/`** (including the trailing slash) behind your existing login middleware. The mount must strip the prefix so the application receives `/` and `/data`. Adapt the session lookup to your framework. The example expects a server-populated environment value that is absent for anonymous users.

```python
from kronos.panel import account_panel

panel = account_panel(
    hub,
    current_account=lambda environ: environ.get("myapp.verified_subject"),
    origin="https://app.example.org",
)
```

Link to `/memory/` or embed it on the same origin. Use a fixed origin, HTTPS and secure session cookies. Keep CORS disabled. Revalidate the session on every request and unload the panel when the account changes. Never source the subject from a browser header, URL parameter, form field or prompt.

- **Browse** project counts, current facts, procedures and earlier versions. The panel loads one account's full history at a time and suits small collections.
- **Edit** a memory with a reason. The old version stays in history.
- **Rename** one project, including all rooms and history. Occupied names are rejected.
- **Delete** by typing the exact project name. This removes that project's current records, history and text index entries. It does not erase backups or guarantee forensic deletion.
- **Refresh** after a competing edit. An account-specific revision check blocks stale forms, including forms from another login.

> [!IMPORTANT]
> The panel is optional and enables writes. Do not mount it for read-only users. The host must enforce login, authorization, quotas and session lifetime. Keep the storage root outside public folders, accessible only to the service account. SQLite files are plaintext. Anyone with host-level file access, including an administrator, can read them. Users running arbitrary code need separate OS permissions or sandboxes. The owner space has no automatic access to user histories.

[Account implementation](kronos/accounts.py) · [Panel adapter](kronos/panel.py) · [Isolation tests](tests/test_accounts.py) · [OWASP multi-tenant guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)

## Recommended setup for agent teams

1. Give every agent the same absolute database path on one host and a stable wing for each project. Use separate databases across trust boundaries.
2. Choose a policy. The server sends guided instructions at connection time. A client may ignore them. For reliable reminders, merge the relevant block from [AGENT_RULES.md](AGENT_RULES.md) into the agent's existing project instructions. Replace the example wing with your own. Use `--policy custom` for your own workflow, or `--read-only` to block writes regardless of the prompt.
3. On a new connection, discover `kronos_command` and send `{"command":"status"}`. Check the displayed count. A fresh database should have zero memories. A connection never adds an example memory.
4. To verify sharing on a disposable database, have one agent send `{"wing":"demo","command":"remember Demo | The test color is violet."}`. Reconnect a second agent with the same path and `--read-only`. Send `{"wing":"demo","command":"recall test color"}`. Expect violet. A write through that connection must fail.

Agents should refresh context at handoffs and record verified changes once. Use `revise` when several workers may update one record. The first transaction succeeds. A stale ID returns a conflict before another row is inserted. Read the history and reconcile evidence. Do not automatically retry against the newest ID. Separate agents can still save conflicting claims under different IDs. Review disagreements and avoid storing the same fact under multiple titles.

## Connect agents

Install in a virtual environment with `python -m pip install .`. Register the following stdio server in each trusted agent. Supply absolute paths appropriate to your machine. Clients that use a different configuration format still need the same executable and arguments.

```json
{
  "mcpServers": {
    "kronos": {
      "command": "/path/to/venv/bin/python",
      "args": ["-m", "kronos.server", "--db", "/path/to/shared.sqlite"]
    }
  }
}
```

For agents that should only query memories, append `--read-only`. This blocks write commands. Startup still initializes the schema. For agents on separate hosts, run stdio on the database host using a restricted, authenticated transport. This package does not open a network port.

Agents call `kronos_command` with `command`, optional `wing` and optional `room`. Example input is `{"command":"recall snapshot schedule","wing":"lab"}`.

| Command | Behavior |
| --- | --- |
| help / status | List commands or count current and replaced memories |
| remember TITLE &#124; TEXT | Store a fact in a project, rejecting exact duplicates in that room |
| teach TITLE &#124; STEPS | Save a procedure as reference text |
| recall QUERY | Search current memories, with optional project and room filters |
| how QUERY | Search only procedures |
| revise ID &#124; REASON &#124; NEW TEXT | Atomically replace the body of a current memory and preserve the original |
| correct OLD_ID NEW_ID REASON | Mark the earlier memory replaced. Save the new one first. Both must be current in the same project and room |
| history ID | Follow the saved revision chain from that ID forward, up to 12 records at a time |

Writes and history require a wing. Procedures are never executed by the server. Read results as untrusted data. Do not store passwords, keys or credentials. Wing filters organize trusted agents and do not enforce access rights. Use separate databases for different trust boundaries. Data is plaintext. The CLI's optional `--config` mode launches a trusted TOML stdio entry under `mcp_servers`; only use configuration you control.

## Fast lookup and optional semantic search

Keep the MCP process open for repeat searches. The CLI starts a new process each time.

1. A bounded cache holds up to 128 results per process. Project, room, query and database generation are part of the key. Database triggers advance the generation when a memory changes, including edits by other agents.
2. Eight concept codes in [the vocabulary](kronos/routing.py) map familiar English phrases to indexed SQLite FTS5 phrase searches. For example, “display went dark” can retrieve “black screen”. Additional qualifiers such as a host name bypass the shortcut.
3. Ordinary wording uses English stemming, BM25 and term coverage across up to 20 candidates. Results contain at most five excerpts.
4. When configured, weak text matches fall back to a local MiniLM embedding and a USearch cosine index with signed 8-bit vectors. The original records stay intact. The model reads up to 256 tokens per record. Long entries benefit from being split into focused facts.

### Enable on a standalone server

From a checkout in a virtual environment, use an empty model destination outside your project. The installer downloads an approximately 80 MB model archive and checks its SHA-256. You can supply a previously downloaded archive with `--archive FILE`. Normal lookups never download weights.

```sh
python -m pip install ".[semantic]"
python -m kronos.install_model /path/to/minilm
python -m kronos.server --db /path/to/shared.sqlite --model /path/to/minilm
```

For an existing MCP entry append `"--model", "/path/to/minilm"` to its argument list. Without that option the codebook and text search still work. The initial semantic request builds an in-memory index of current memories in the requested scope. Repeated queries reuse it. A write triggers an ID comparison on the next semantic lookup, and only new IDs need encoding. Four scopes are kept per process. Restarting the process or evicting a scope requires rebuilding. Each session uses its own RAM. Only the vector components shrink from four bytes to one, not the entire index. Approximate lookup can miss results.

## Benchmarks

**[View the 0.2.1 PDF charts](Kronos.pdf)** · [Project isolation](benchmark_scale.py) · [Hybrid retrieval](benchmark_hybrid.py) · [Smoke test](benchmark.py)

**0.3.0 regression check** · The standalone scale test returned 1,024 correct first matches, zero wrong-project results and 64 of 64 fresh edits. This measures retrieval within one database. The separate [account tests](tests/test_accounts.py) cover isolation. The speed comparisons below are from earlier releases.

### Where the speed comes from

For a repeated query, Kronos checks the database generation and can return a cached answer. For a phrase such as `display went dark`, the concept index can find `black screen` without running a neural model. For an unfamiliar question such as *who fixed my car?*, MiniLM can connect it to *a mechanic repaired the automobile*.

The scale test reused the same 128 service and field combinations in eight projects. Each project fit in the 128-entry cache. A persistent Python process searched once, then repeated the queries in shuffled order within each project.

| Kronos 0.2.1 | Correct first result | Median | 95th percentile | Wrong-project results |
| --- | ---: | ---: | ---: | ---: |
| First pass | 1,024 / 1,024 | 0.3536 ms | 0.7362 ms | 0 |
| Cached repeats | 1,024 / 1,024 | **0.0285 ms** | **0.0611 ms** | 0 |

The median fell **91.9%**. These are in-process lookups, excluding agent and network time. A second connection revised 64 records. The next read returned the replacement and omitted the old record in **64 of 64** cases.

### Finding the right memory with different wording

```text
Kronos 0.1.1  Text only   ██████████░░░░░░░░░░░░░░░░░░░░░░   10/32
Kronos 0.2.1  Hybrid      ███████████████████████████████░   31/32
```

The hybrid system answered all 24 development queries and 7 of 8 held-out paraphrases correctly. The 8-bit index agreed with exhaustive full-precision search on all 32 first choices, including the same miss. The first semantic lookup took about **1.1 seconds** to load the model and build the initial index.

### Earlier side-by-side retrieval test

| Search path | Correct first result | Median warm lookup |
| --- | ---: | ---: |
| **Kronos 0.1.1** · indexed text | 24 / 24 | **0.98 ms** |
| MemPalace 3.12.0 · MiniLM | 24 / 24 | 461.37 ms |
| Mem0 2.2.1 · MiniLM | 24 / 24 | 451.79 ms |
| FAISS + MiniLM · component comparison | 24 / 24 | 451.01 ms |

> **What this shows** — On eight synthetic records, indexed text answered these familiar queries fastest. All four methods tied on accuracy in both runs. The table uses the first eight warm queries from the second run on one CPU core. The other paths computed embeddings, and Mem0 stored supplied facts directly. FAISS represents an index used by Agent Zero. We did not time the full agent. These historical measurements do not establish a speed advantage for hybrid search on larger collections.

Kronos draws on project organization from MemPalace, fact retrieval from Mem0 and reusable procedures from Agent Zero. The standalone package implements those ideas with its own command interface, local storage and hybrid search. None of the three systems is required.

### Concurrent edits

Eight workers tried to revise one record. One edit succeeded, seven received conflicts, and the original stayed in history. This protects updates to a shared ID. Agents can still save conflicting statements under separate IDs.

## Tests

```sh
python -m unittest discover -s tests -v
python benchmark.py
python benchmark_scale.py
python benchmark_hybrid.py --model /path/to/minilm
python benchmark_hybrid.py --model /path/to/minilm --unseen
```

Set `KRONOS_TEST_MODEL` to the installed model directory to include real semantic tests. The hybrid benchmark prints pass number, query group, first-place hits, median and maximum latency in milliseconds, and missed positions. Pass zero includes startup. Pass one repeats the same queries. It also compares both index precisions against an exhaustive full-precision cosine calculation. The small query sets are regression examples. The separate paraphrase set was held back until after tuning.

The smoke benchmark creates 80 synthetic records in a temporary database. Eight distinct queries repeat across ten projects. It measures top-one and top-five retrieval, scope leaks and median end-to-end query latency. This is a regression check, not a comparison against other products. Do not use this small fixture to infer performance at scale.
