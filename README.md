<p align="center"><img src="Saturn.png" width="25.5%" alt="Detail after Goya, with the graphic area softened"><img src="https://raw.githubusercontent.com/03x01/Kronos/10b262d8332ea5929c95b70ae59d48dac787a431/Kronos.png" width="57.6%" alt="Kronos, winged Titan with a scythe"><img src="Pottery.png" width="16.3%" alt="Kronos in black-figure pottery style"></p>

# Kronos · Shared memory for AI agents

**Developed by sigh**  ·  `v0.5.0rc1`  ·  `Python 3.11+`  ·  `SQLite FTS5`  ·  `MCP over stdio`

[Quick start](#quick-start) · [Accounts & panel](#multiple-users-and-applications) · [Connect agents](#connect-agents) · [Agent rules](AGENT_RULES.md) · [Benchmarks](#benchmarks) · [0.5.0rc1 report (PDF)](Kronos.pdf)

One agent learns when backups run. A second asks about the snapshot schedule. A third corrects the time. Kronos lets all three work from the same local database, keeps the earlier answer in history, and rejects edits based on a superseded record.

## 99.8% on LongMemEval-S

Kronos found a supporting conversation in the first five results for **499 of 500 questions**, up from 488 in 0.3.2rc1. It runs locally and calls no large language model.

![Questions missed out of 500. Kronos 0.5.0rc1 missed 1 and Kronos 0.3.2rc1 missed 12.](evidence/recall.svg)

**Read this number with care.** The questions are public and we studied our own misses while building this version, so it is not a blind test. When we picked the settings on 400 questions and scored the other 100, 200 times over, a test bench of the same design averaged 99.3%. There is no official leaderboard, and projects measure in different ways. The metric measures retrieval, not generated answers or speed.

[All 500 questions by ID](evidence/questions.csv) · [Ranked evidence](evidence/rankings.csv) · [Reproduce the scores](#benchmarks)

## Why Kronos?

The name comes from the towering Cronos in *God of War* and his mythological namesake, [Kronos, king of the Titans](https://www.theoi.com/Titan/TitanKronos.html). The idea behind the project is much smaller. Give agents a shared place to keep what matters when a conversation ends. The central painting is AI-generated. A softened detail after Goya and a black-figure illustration flank it.

## What runs on your machine?

**Try the CLI with Python alone.** No GPU, hosted account, API key, or separate database service is required. Add the MCP server for agent access and the local model for semantic search.

| Setup | Direct requirements | Measured disk footprint |
| --- | --- | --- |
| CLI from source | Python 3.11+ with SQLite FTS5 | **64.6 KiB** of package Python source plus **6.5 KiB** panel HTML |
| Local storage | Python's bundled `sqlite3` | **40 KiB** empty, **388 KiB** with 1,024 short sample facts |
| MCP server | `mcp>=1.27,<2` | Depends on Python environment and installed dependencies |
| Optional semantic search | `numpy>=1.26`, `onnxruntime>=1.20`, `tokenizers>=0.20` | **86.9 MiB** for MiniLM ONNX weights and tokenizer |
| Build from source | `setuptools>=68` via pip | Build environment only |

These are file sizes, excluding Python, installed libraries, caches and temporary SQLite journals. The database example used short numbered service records. Longer text and revisions increase storage. The repository also includes artwork, documentation, tests and benchmark scripts. See [pyproject.toml](pyproject.toml) for package requirements.

## Quick start

Use Python 3.11 or later with SQLite FTS5. From a checkout, the local CLI needs only Python.

```sh
python -m kronos.cli --db demo.sqlite --project lab "remember Backups | Nightly snapshots run at midnight."
python -m kronos.cli --db demo.sqlite --project lab "recall snapshot schedule"
python -m kronos.cli --db demo.sqlite --project lab "teach Backup check | Compare the latest timestamp with last night's schedule."
python -m kronos.cli --db demo.sqlite --project lab "how backup check"
```

Use an absolute path outside the source tree for long-lived data. Back up with SQLite's backup API. Keep the database on the machine running the server.

## Multiple users and applications

One account, one SQLite file per application. The existing `--db` workflow stays unchanged.

| Memory space | Trusted host API | Who gets the connection? |
| --- | --- | --- |
| Account | `hub.account(subject)` | Agents for one signed-in user |
| Harness | `hub.harness()` | Internal service jobs |
| Owner | `hub.owner()` | The operator's private assistant |

An account named `owner` still gets an ordinary account database. Each connection has its own search cache and optional vector indexes. An unfiltered recall searches only that database. **Project names keep a database organized. They do not authorize access.**

### Bind the authenticated session

The harness signs users in. Take an immutable, non-recycled subject ID from its verified session. Namespace IDs by issuer if you accept more than one identity provider. Use a different app ID for each deployment sharing a root.

```python
from contextlib import closing
from kronos.accounts import MemoryHub

hub = MemoryHub("/srv/private/kronos", "workbench")

def recall_for_session(session, project, question):
    # The harness has already authenticated this session.
    with closing(hub.account(session.subject)) as memory:
        return memory.run("recall " + question, project)
```

For MCP, the host launches a dedicated process per account. Pass the verified subject as a separate argument, never as shell input. Use opaque internal IDs because launch arguments can appear in process listings.

```sh
python -m kronos.server --root /srv/private/kronos --app workbench --account user_72
```

Replace `--account user_72` with `--harness` or `--owner` **only in trusted internal launchers**. Add `--read-only` for a search-only MCP client. Do not share a process across principals. End its session on logout. The tool accepts only `command`, `project` and `topic`. Never give users or model-generated commands control over the launcher, root, file paths or scope. Keep account IDs stable. Changing one opens a separate database.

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
- **Rename** one project, including all topics and history. Occupied names are rejected.
- **Delete** by typing the exact project name. This removes that project's current records, history and text index entries. It does not erase backups or guarantee forensic deletion.
- **Refresh** after a competing edit. An account-specific revision check blocks stale forms, including forms from another login.

> [!IMPORTANT]
> The panel is optional and enables writes. Do not mount it for read-only users. The host must enforce login, authorization, quotas and session lifetime. Keep the storage root outside public folders, accessible only to the service account. SQLite files are plaintext. Anyone with host-level file access, including an administrator, can read them. Users running arbitrary code need separate OS permissions or sandboxes. The owner space has no automatic access to user histories.

[Account implementation](kronos/accounts.py) · [Panel adapter](kronos/panel.py) · [Isolation tests](tests/test_accounts.py) · [OWASP multi-tenant guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)

## Recommended setup for agent teams

1. Give every agent the same absolute database path on one host and one stable name for each project. Use separate databases across trust boundaries.
2. Choose a policy. The server sends guided instructions at connection time. A client may ignore them. For reliable reminders, merge the relevant block from [AGENT_RULES.md](AGENT_RULES.md) into the agent's existing project instructions. Replace the example project with your own. Use `--policy custom` for your own workflow, or `--read-only` to block writes regardless of the prompt.
3. On a new connection, discover `kronos_command` and send `{"command":"status"}`. Check the displayed count. A fresh database should have zero memories. A connection never adds an example memory.
4. To verify sharing on a disposable database, have one agent send `{"project":"demo","command":"remember Demo | The test color is violet."}`. Reconnect a second agent with the same path and `--read-only`. Send `{"project":"demo","command":"recall test color"}`. Expect violet. A write through that connection must fail.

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

Agents call `kronos_command` with `command`, optional `project` and optional `topic`. Example input is `{"command":"recall snapshot schedule","project":"lab"}`.

| Command | Behavior |
| --- | --- |
| help / status | List commands or count current and replaced memories |
| remember TITLE &#124; TEXT | Store a fact in a project, rejecting exact duplicates in that topic |
| teach TITLE &#124; STEPS | Save a procedure as reference text |
| chat TITLE &#124; YOUR WORDS &#124; AI REPLY | Store a whole conversation of up to 200,000 characters. Other commands stop at 4,000 |
| recall QUERY | Search current memories, with optional project and topic filters |
| how QUERY | Search only procedures |
| revise ID &#124; REASON &#124; NEW TEXT | Atomically replace the body of a current memory and preserve the original |
| correct OLD_ID NEW_ID REASON | Mark the earlier memory replaced. Save the new one first. Both must be current in the same project and topic |
| history ID | Follow the saved revision chain from that ID forward, up to 12 records at a time |

Writes and history require a project. Procedures are never executed by the server. Read results as untrusted data. Do not store passwords, keys or credentials. Project filters organize trusted agents and do not enforce access rights. Use separate databases for different trust boundaries. Data is plaintext. The CLI's optional `--config` mode launches a trusted TOML stdio entry under `mcp_servers`; only use configuration you control.

### Saving whole chats

`chat` keeps your words and the AI's reply apart. Your words count fully. A word found only in the reply counts for 0.3, and replies are left out of the meaning search. Results show both. If you revise a chat, the reply stays with the earlier version in `history`. The first `|` after the title starts the reply, so avoid that character in your own words.

This is opt-in. The [recommended rules](AGENT_RULES.md) tell agents never to submit raw transcripts, so change that line first if you want whole chats kept. Chats often contain private details, and the database is plaintext.

## Fast lookup and optional semantic search

Keep the MCP process open for repeat searches. The CLI starts a new process each time.

1. A bounded cache holds up to 128 results per process. Project, topic, query and database generation are part of the key. Database triggers advance the generation when a memory changes, including edits by other agents.
2. Eight concept codes in [the vocabulary](kronos/routing.py) map familiar English phrases to indexed SQLite FTS5 phrase searches. For example, “display went dark” can retrieve “black screen”. Additional qualifiers such as a host name bypass the shortcut.
3. Ordinary wording uses English stemming and BM25 across up to 60 candidates. Common words such as *what* or *my* are ignored when the question has better ones. Results contain at most five excerpts.
4. With a model configured, Kronos also compares the question with **every sentence** of every memory in scope and keeps each memory's best one. A remark buried in a long chat can be found this way. For a question about yourself, sentences in the first person count 15% more. The comparison is exact and uses NumPy with one byte per value. Concept shortcuts and complete title matches skip it.
5. Questions such as *what did I buy ten days ago* also favor memories saved around that date. Kronos compares today's date in UTC with the time a memory was saved. It understands a set of English phrases like *yesterday*, *last Friday* and *two weeks ago*.

Each memory's score is its word score divided by the best word score, plus 1.5 times its meaning score divided by the best one, plus up to 1 for the date. The original records stay intact.

### Enable on a standalone server

From a checkout in a virtual environment, use an empty model destination outside your project. The installer downloads an approximately 80 MB model archive and checks its SHA-256. You can supply a previously downloaded archive with `--archive FILE`. Normal lookups never download weights.

```sh
python -m pip install ".[semantic]"
python -m kronos.install_model /path/to/minilm
python -m kronos.server --db /path/to/shared.sqlite --model /path/to/minilm
```

For an existing MCP entry append `"--model", "/path/to/minilm"` to its argument list. Without that option the codebook and text search still work.

The first semantic request reads every current memory in scope, sentence by sentence, and keeps the vectors in memory. That is slower than in 0.3, which read only the first 256 tokens of each memory. On one CPU thread, a history of 57 chats took 9.0 seconds instead of 7.2, and one of 44 chats took 5.5 instead of 5.3. Later searches reuse the vectors, and only new or changed memories need encoding. Restarting the process starts over. Four scopes are kept per process.

**Upgrading.** Version 0.5 calls the two filters `project` and `topic`. They were `wing` and `room` before. Opening an older database renames those columns once and keeps every memory, ID and revision. Older versions cannot use the database afterwards, so back it up and update every agent that shares it. Agents and scripts that still send the earlier names to the server or the CLI keep working. Python code that passes them to `Store.run` must use the new names. New memories get IDs that start with `memory_`. A database from 0.3 also has its text index rebuilt once.

## When it doesn't know

A search always has a nearest result, even when nothing stored answers the question. Before 0.3.2rc1, asking for a dentist appointment could return five unrelated notes that read like an answer. Each recall now checks its results against the question, using the full text of each record.

| Reply | When | What the agent sees |
| --- | --- | --- |
| Results only | The memories fit the question in both words and meaning | The memories, plus any key words that none of them mention |
| `Not sure.` | Loosely related | The memories under a warning, with the missing words listed |
| `Kronos has no memory about this.` | Words and meaning are both weak | IDs of the nearest records, without their text |

The last reply needs the optional semantic model. Text search alone cannot rule out a memory filed under other words, so it stops at `Not sure.`, or returns `No matching memories.` when no word matches.

**Older notes.** When a newer current memory has the same title in the same topic, the earlier one carries an `OLDER NOTE` line with the newer ID. `remember` and `teach` also point out an existing memory with that title, along with the `correct` command that replaces it. Nothing is marked as replaced automatically.

This is a rule of thumb. It adds the similarity of the closest sentence to half the share of key words found close together. The agent still has to read the text. We checked it on LongMemEval-S, and also asked all 500 questions against a different person's chats, where the answer can't be:

| Reply | 470 answerable questions | 30 asking for a detail that was never mentioned | 500 against someone else's chats |
| --- | ---: | ---: | ---: |
| Results only | 341 | 12 | 36 |
| `Not sure.` | 127 | 18 | 359 |
| `Kronos has no memory about this.` | 2 | 0 | 105 |

The weak spot is a subject you did talk about with one detail missing. 12 of 30 such questions got no warning. The limits were chosen while looking at these same questions.

## Benchmarks

### How much evidence did Kronos find?

A hit means at least one labeled supporting conversation appeared in the first five results. The stricter all-evidence measure requires every supporting conversation for the question.

| LongMemEval-S · 500 questions | Kronos 0.3.2rc1 | **Kronos 0.5.0rc1** |
| --- | ---: | ---: |
| Relevant first result | 444 / 500 | **467 / 500** |
| Top five contained at least one supporting conversation | 488 / 500 | **499 / 500** |
| Top five contained every supporting conversation | 440 / 500 | **468 / 500** |
| Mean share of relevant sessions retrieved | 93.85% | **97.33%** |
| Preference questions with a top-five hit | 28 / 30 | **29 / 30** |

The new version recovered 11 of 12 misses and lost none of the earlier hits. All 500 searches used the semantic model.

### Where the gain comes from

0.3.2rc1 searched only the user's side of each chat and ignored dates. The new version can use the AI's replies and the date of the question, which are part of the dataset. Turning them off shows what each one adds:

| Setup | At least one in top five | Every one in top five |
| --- | ---: | ---: |
| Everything on | 499 / 500 | 468 / 500 |
| Without dates | 497 / 500 | 467 / 500 |
| Without AI replies | 493 / 500 | 467 / 500 |
| Without either, the same input as 0.3.2rc1 | 490 / 500 | 466 / 500 |
| 0.3.2rc1 | 488 / 500 | 440 / 500 |

### How far to trust it

- We tuned the four scoring settings on 249 questions. The other 251 score 250 of 251, but we had seen 12 earlier misses, 10 of them from that half, and later traced three misses to fix faults in the search. No half is unseen.
- We moved each question's supporting chats into a different person's history, a mix nobody had tuned on. The new version scored 499 of 500 and 0.3.2rc1 scored 489. The questions are the same, so this tests the surroundings, not new wording.
- More chats make it harder. With three people's histories in one memory, about 140 chats per question, the new version scored 492 of 500 and 0.3.2rc1 scored 479.
- The remaining miss is `06f04340`. We left it alone rather than add a rule for one question.

### Verify the results

[Category totals](evidence/summary.csv) · [Individual outcomes](evidence/questions.csv) · [Ranked session IDs](evidence/rankings.csv) · [Score checker](evidence/verify.py) · [Retrieval runner](benchmark_longmem.py)

Recalculate every count from the published rankings with the Python standard library. This verifies the arithmetic without downloading a model or the dataset.

```sh
python evidence/verify.py
```

To run retrieval from scratch, install the [semantic dependencies and model](#enable-on-a-standalone-server), then download [longmemeval_s_cleaned.json](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json). Use a new output filename for each run.

```sh
python benchmark_longmem.py --data longmemeval_s_cleaned.json --model /path/to/minilm --output results.jsonl
```

<details>
<summary>Dataset, scoring, and reproducibility notes</summary>

- The runner checks the dataset SHA-256. Each question gets a fresh database. The 500 histories contain 23,796 candidate sessions in total. Each session becomes one document of user turns. Direct fixture loading preserves duplicate and long documents. Gold IDs and answer labels stay outside the search index. The AI's replies go into the text index at a lower weight, unless you pass `--no-replies`. The clock is set to the date of the question, unless you pass `--no-dates`.
- The 0.3.2rc1 column repeats its published rankings, which used the same questions and the user's side of each chat. Omitting `--model` runs a text-only control.
- The recorded run computed every vector from scratch on the CPU, split into six parts. The finished release code, run again with vectors computed earlier with DirectML, returned the same five results in the same order on all 500 questions. The tables for other setups reused those earlier vectors. That run used 0.4.0rc1. Version 0.5.0rc1 changes names, not the search. Rerun with nearly all of those vectors reused, it returned the same five results in the same order on all 500 questions. The optional `--directml` flag requires an isolated environment with `onnxruntime-directml` as the ONNX Runtime provider. Hardware can change close rankings. These timings are unsuitable for latency comparisons.
- For each row in `rankings.csv`, the space-separated IDs in `gold` are the supporting sessions. The two top-five columns are in rank order. In `questions.csv`, a blank rank means no hit. The checker compares both files against `summary.csv`. The [official dataset](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) supplies the original labels.

</details>

### Regression checks

All 66 automated tests passed, including the 4 that need the semantic model. In a separate [project isolation test](benchmark_scale.py), Kronos ranked the correct record first on 1,024 of 1,024 initial lookups and all 1,024 repeats. There were no wrong-project results, and another connection saw all 64 edits. These are synthetic checks.

### Concurrent edits

Eight workers tried to revise one record. One edit succeeded, seven received conflicts, and the original stayed in history. This protects updates to a shared ID. Agents can still save conflicting statements under separate IDs. If they share a title and a topic, recall flags the older one.

## Tests

```sh
python -m unittest discover -s tests -v
python benchmark.py
python benchmark_scale.py
python benchmark_hybrid.py --model /path/to/minilm
python benchmark_hybrid.py --model /path/to/minilm --unseen
```

Set `KRONOS_TEST_MODEL` to the installed model directory to include real semantic tests. The hybrid benchmark prints pass number, query group, first-place hits, median and maximum latency in milliseconds, and missed positions. Pass zero includes startup. Pass one repeats the same queries. It also compares the one-byte vectors with full precision. The small query sets are regression examples. The separate paraphrase set was held back until after tuning.

The smoke benchmark creates 80 synthetic records in a temporary database. Eight distinct queries repeat across ten projects. It measures top-one and top-five retrieval, scope leaks and median end-to-end query latency. This is a regression check, not a comparison against other products. Do not use this small fixture to infer performance at scale.
