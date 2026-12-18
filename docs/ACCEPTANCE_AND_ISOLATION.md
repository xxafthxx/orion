# Task acceptance and isolated self-development

Coding tools accept optional `checks`, a list of concrete requirements:

```json
[{"kind":"file","path":"README.md"},
 {"kind":"contains","path":"README.md","value":"npm run build"}]
```

ORION checks actual files, rejects missing/empty files or missing literal content, and sends failures back to
that job's selected provider for at most two repairs. Checks cannot execute commands and cannot access private
or out-of-project paths. Checks are included in saved coding-job recovery records. Revisions preserve these
checks: if a correction supersedes one, it must be replaced through a new task with updated checks rather than
silently dropping an acceptance requirement.

For external projects, Claude and Codex now receive the same ORION-owned supported web install/build/browser
checks previously used for local coding. Local coding retains its existing bounded coordinator. Worker prose
is labelled separately from verification. File/content checks do not certify semantic correctness, interactions,
visual quality or complete coverage of the user's request; absent explicit checks is stated openly. No extra
planning-model call or framework was added.

Self-development now saves the existing baseline and prepares an independent source checkout under the Windows
TEMP directory (`orion-selfdev-*`). It has its own Git metadata. Source bytes and Windows line endings are
preserved; runtime data, .env and dependencies are not copied. The coding worker operates there. ORION runs its
self-test against that source with the installed Python and existing model assets (`ORION_MODELS_DIR`). Test
storage stays isolated. Existing regression files cannot be weakened or deleted by automatic promotion; such
changes require manual review. New regression files are allowed.

Only after acceptance and self-tests pass does ORION apply the candidate. Production source is compared with
the baseline before application, with per-file checks and a final comparison. Concurrent edits block completion.
Promotion writes files atomically one at a time; cancellation/error restores only this task's applied files.
Subsequent edits to those same files are preserved and reported for manual reconciliation, never reset away.
Pause/revise retains the candidate and uses the existing provider/model and process controller. A revision
accepted during restart countdown first rolls back the previous promotion before another attempt. Source
snapshots/undo records and the existing restart handoff remain. No agent restarted production during development.

This is source/workflow isolation, not a VM or an OS security sandbox. Existing provider permissions still apply;
Python/model assets are shared, and an unrestricted malicious worker could access other user files. External
editors do not participate in a filesystem-wide transaction. Candidates are retained for inspection rather than
recursively deleted automatically; saved jobs record their location for explicit recovery. Recovery remains a
new transaction, not resurrection of an old process or rollback boundary.

Regression entry point: `.venv\Scripts\python.exe -m scripts.test_acceptance`.
The full self-test includes these checks along with cancellation, revision, security and local-coding coverage.
