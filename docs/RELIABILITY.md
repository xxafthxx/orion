# ORION reliability and improvement workflow

Implemented source changes, 18 November 2026. Production activation requires ORION's own restart.

## Dispatch and execution

The original failure had two independent causes: provider selection inspected only the latest utterance,
and model prose was streamed to the speaker without checking whether an action had been dispatched.
Natural confirmations such as "Okay, just do Codex then" also missed the provider-reply parser.

Explicit self-development commands now dispatch directly. Explicit research requests dispatch to the
read-only expert tool, including when the model tries to select an editing tool instead. The most recent
explicit provider remains available for follow-ups; conflicting choices still require clarification.
Stop clears pending requests and the remembered choice. High-effort instructions reach Codex as its
per-process reasoning-effort setting. The full latest expert report is retained as reference material for
implementation; it is not promoted to user authority.

Responses are buffered until tool intent is known. Recognized unsupported action claims get at most two
repair attempts, followed by an execution-status statement. Tool preambles are not spoken. Background
acceptance and completed execution are separate receipt states. This is a deterministic guard for common
claim patterns, not a proof that every natural-language statement is correct. Buffering can increase time
to first speech; inference, speech recognition and synthesis timings are measured separately.

Multi-step requests receive a bounded action/verification checklist. The existing tool loop now caps
individual tool calls as well as rounds, checks time budgets, validates parameter types and enumerations,
and suppresses duplicate background calls within a turn. Local inference has an owned-request timeout.
Background events cannot launch new tools. Existing cooperative cancellation and process-tree cleanup remain.

## Tools, memory and recovery

- `calculate`: bounded arithmetic AST, with no names, calls or code execution.
- `search_documents`: offline content search in configured projects, returning paths, line numbers and excerpts.
  Supports text/Markdown/RST/CSV, not PDF or Word parsing; skips hidden directories, data and dependencies.
- `reliability_status`: hardware/model baseline, tool outcomes, blocked claims and latency samples.
- Memory has source, scope, verification and optional expiry. Expired records are excluded from retrieval.
  Corrections retain the previous value in `memory_history`; explicit forgetting deletes that history too.
  Similar wording alone no longer discards a correction or overwrites another person's fact after model failure.
  Legacy rows migrate additively with `unverified` provenance; no existing facts are rewritten.
- Coding checkpoints preserve the brief, revisions, provider/model, attempt and stage in `data/jobs.db`.
  `task_status` reports interrupted saved jobs. `recover task <id>` queues an explicit fresh transaction using
  existing partial files. Recovery does not claim to restore an old worker or its original rollback boundary.
  Production never automatically resumes jobs after a crash.

Telemetry is capped at 10,000 records in `data/reliability.db`; it excludes prompts, arguments and tool output.
Coding checkpoints contain the briefs necessary for recovery and are local, like the existing chat database.
The latest expert report is kept in the local store. No new cloud upload or model download is performed.

## Evaluation and local optimization

Run from the ORION folder using `.venv\Scripts\python.exe`:

```text
scripts\selftest.py
scripts\selftest.py --live --ask "Calculate 125 times 1.2 using the calculator."
-m scripts.test_reliability
-m scripts.evaluate --split development
-m scripts.evaluate --split heldout
-m scripts.evaluate --category arithmetic --context 8192
-m scripts.evaluate --model <already-installed-model> --split development
```

The 100 synthetic evaluation cases have 80 development and 20 held-out entries. Cases cover arithmetic,
status, memory retrieval, diagnostics, document search, development, research, coin flips, prohibited
actions and basic knowledge. The runner never executes selected tools. Reports record routing, argument
validity, unsupported claims and latency; they do not establish factual accuracy or end-to-end completion.
Self-tests separately exercise actual dispatch with stub workers, failure paths, cancellation, recovery,
memory migration and real safe tool calls. Live checks use a private service and isolated test databases.

Use development cases for tuning. Retain held-out results as validation evidence; if using their failures
to tune a model, replace those cases with fresh held-out tasks. Compare accuracy before latency and retain
the current model/settings until a candidate improves measured outcomes. Settings are overridden only in
the evaluation process; running the evaluator never edits `config.yaml` or downloads models.

## Remaining empirical work

Gemma 4 12B remains the baseline. The roadmap's later experiments (larger/specialist models, LoRA,
semantic embeddings, direct llama.cpp and speculative decoding) are conditional on measured benefit.
This change provides evaluation and timing infrastructure; it does not train weights, fabricate reviewed
training examples, certify an offline voice session, or claim those experiments have succeeded.
FTS retrieval, Ollama and the existing model residency setting remain in use.

For future improvements: reproduce a recorded failure, add a stable acceptance check, preserve unrelated
Git changes, implement with the selected provider, run quick plus targeted live tests, record actual results
in `CHANGES.md`, and let ORION handle activation. Never weaken an acceptance check to make a patch pass.
