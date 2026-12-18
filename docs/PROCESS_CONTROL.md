# ORION process control

Implemented on 17 November 2026.

## Stop a task

- Say or type **stop**, **stop everything**, **stop coding**, **cancel Codex**, **stop Claude**, or **stop the local model**.
- Use the **CANCEL** button on an individual task in Mission Control.
- **STOP / Escape** interrupts the response, invalidates queued requests, and requests cancellation of all running tools.
- Starting microphone capture only interrupts the response. It does not cancel background coding while you ask about progress.
- `task_status` reports task IDs, active coding provider, progress and cancellation state. `cancel_task` accepts an ID, provider, tool name, `coding`, or `all`.

Direct stop phrases are handled before the model queue, including while a foreground tool or model request is busy.
A task stays **cancelling** until its worker exits and any rollback finishes. Cancellation never triggers provider fallback or repair retries.

## Coding and rollback

Claude Code, Codex and the local opencode runner use the same cancellation mechanism. Each worker and its children
(including commands and private test services) belong to a Windows Job Object. The worker starts suspended, is assigned
to that job, and only then runs. A stop terminates that job, not every process named Python, Claude, Codex or Ollama.
Silent workers can be stopped; they do not have to emit another progress message.

Self-development snapshots the pre-task code, including pre-existing local changes. A cancelled development job first
stops its workers, then restores the snapshot and removes new non-ignored files. Ignored `data/` and `.env` stay outside
rollback. Restart and development-history flags are restored. If worker termination cannot be confirmed, rollback is
withheld and an error is reported instead of restoring files while a worker might still be writing them.

Coding tasks aimed at ORION's own directory use this transactional self-development path, whichever coding provider
is chosen. The development lock also blocks concurrent undo. Normal coding in other project folders stops its worker
but retains partial edits in that project; it does not automatically reset somebody else's repository.

Self-development remains cancellable during its restart countdown. The final handoff to a new service is atomic with
respect to cancellation; once that handoff is accepted, the task can no longer be cancelled. The new service must load
this implementation before these controls are available in production.

## Local model and other tools

Each direct Ollama inference request has its own async connection. Cancellation cancels that request and closes its
connection, even before the first token arrives. It does not kill or unload the shared Ollama service.

All tool runs have cancellation tokens. Multi-step work checks them at progress/stage boundaries and before later
browser operations, lead saves and selected desktop actions. Owned helper commands and self-tests use the same
process-tree control. Ordinary OS/library calls finish their current bounded operation before the next cancellation
checkpoint; a running browser navigation can therefore take up to its existing timeout before cleanup completes.
The research browser closes when its cancelled operation unwinds.

A stop is not a universal undo: files already written by ordinary file tools, saved leads, opened user applications,
mouse clicks, and requests already accepted by the separate Marketing Agent are not reversed. ORION does not claim
that cancelling its request stops work already owned by that other application.

## Rechecked capabilities in this project

ORION already includes:

- Claude, Codex and local coding providers, usage/cooldown tracking, model selection and automatic fallback.
- Long-term memory: saved facts/preferences, automatic extraction and relevant-memory retrieval. This is separate
  from the bounded conversation context and does not promise complete recall of every past exchange.
- Voice end-of-turn detection, response continuation checks, screen/mouse control, project initialization,
  workspace file tools, marketing/lead tools, reminders, and the ARIA poodle HUD mascot.

The HTTP/WebSocket service is still localhost-only and its command WebSocket still lacks authentication/Origin
validation. Coding subprocess environments still filter only agent-prefixed variables rather than use an allowlist.
This change adds cancellation; it does not implement those separate hardening items. Claude/Codex and web searches
remain external services, so ORION is local-first rather than entirely offline.

## Verification

`scripts/test_cancellation.py` exercises real owned dummy process trees and temporary Git repositories without
asking paid coding providers to edit the production project. It covers all three provider adapters, cancellation
before spawn, silent workers, child cleanup, timeouts, no fallback after stop, rollback during coding/testing/restart,
pre-existing work and ignored-data preservation, foreground tools, queue invalidation, microphone interruption,
browser checkpoints, and connection closure before the model's first token.

Run `.venv\Scripts\python.exe -m scripts.test_cancellation` or the full `scripts/selftest.py`, which includes these checks.

Validation on 17 November: full self-test plus private live-model task-status check passed 27/27. The cancellation suite passed 17 checks (with subcases for all providers and rollback phases); response-continuity tests passed 10/10. A separate private WebSocket/Ollama probe confirmed that a stop during generation returned to idle in under one second and the next model request succeeded. No production restart or paid-provider coding job was used for verification.

## Pausing and revising coding jobs

Say `pause coding`, `resume the marketing agent`, `actually, make it green instead`, or
`update <task ID>: keep the existing layout but change the navigation`. You can also use each task's PAUSE, RESUME
and REVISE buttons. A revision resumes work with the updated brief; use pause with an instruction if it must remain
paused. When more than one task matches, ORION asks for its project or ID instead of guessing.

Pause terminates the current worker and its children; it does not leave a cloud inference running behind a suspended
local process. Work already submitted to a provider may still incur usage until that provider observes the disconnect.
Partial edits remain. A new attempt receives the original brief, ordered corrections and the project path, and must
inspect the partial work before continuing. This is a fresh worker with a revised prompt, not in-place editing of a
provider's active inference or access to its private reasoning. Coding checkpoints survive service restarts. Say `resume coding`, `ask Codex to continue where he left off`,
or `recover task <ID>` to explicitly recover a saved job. Recovery starts a new transaction from current files,
with a reference to the retained isolated candidate; it does not restore the old rollback baseline.
Failed/cancelled tasks can be retried explicitly; completed or already-recovered tasks are not rerun.
If several projects match, ORION asks for a task ID. Nothing resumes automatically after a restart.

Explicit provider/model choices are binding. Conflicting or unavailable explicit choices produce a question, and a
job stays paused when the provider the user chose for it is unavailable. A model change affects that job, not
other jobs. When the user names no provider (changed 24 November 2026), ORION chooses: see "Automatic engineer
choice" at the end of this document.
Unknown project names no longer fall back to ORION. Status reports include task ID, project/path, selected model,
stage, brief revision, worker attempt and the last reported activity plus its age. A silent worker is not assigned a
made-up percentage or completion estimate.

Self-development retains the same original pre-task snapshot across worker restarts. Terminal cancellation restores
that snapshot. Other projects retain partial edits on cancellation. `CHANGES.md` is the shared code-change journal;
`recent_changes` adds Git evidence so edits made outside ORION can still be inspected. External agents must follow
AGENTS.md/CLAUDE.md to document their changes; ORION does not monitor arbitrary editor sessions.


## Usage-limit continuation and update reports (20 November 2026)

A usage-limit pause retains the same live job, partial checkout, original brief, ordered corrections,
selected provider/model and cumulative active-time budget. Explicit resume retries that provider even if
its estimated cooldown has not elapsed (for example after buying credits). A new limit pauses it again.
A fresh worker receives bounded recent reports, command outcomes, interruption reason and verification
evidence; these observations are not treated as proof of completion. This is a context handoff, not native
Codex conversation/session resumption. Workers must inspect the current files and finish unverified checks.
The handoff is saved locally with the existing job checkpoint; earlier checkpoints have only their original
brief, progress and candidate path. They cannot retroactively acquire missing worker output.

Before an update restart, ORION displays the task's appended change journal and complete changed-file list,
then starts its cancellable countdown automatically. If the dashboard is disconnected it waits for it to
reconnect; cancellation remains available. The report is also retained in chat and available through
`update_report`. Startup says “Okay, restart complete” after the dashboard reconnects. Private test services
never launch a replacement or terminate themselves through the restart tool.


## Automatic engineer choice, hand-over and the local coding method (24 November 2026)

When a coding request names no provider, the choice is made by code in `orion/router.py`, never by the chat model:

- **Size.** small, medium or large, from the wording of the request and the source files it points at.
- **Ability.** Each engineer's chance to finish a job of that size: a cautious starting figure, corrected by ORION's
  own record of finished and failed jobs in `data/routing.jsonl`.
- **Usage.** For Claude Code and Codex, the percentage left in each limit window against what a job of that size
  has cost before (measured from the record once two jobs exist, an estimate until then). A job that would take a
  plan below `engineers.reserve_percent` does not go to that plan. Codex usage is read from its session logs for
  free; Claude's number is refreshed with one minimal request when it is more than three hours old.
- **Priority.** high: strongest engineer first, reserve ignored. normal: the cheapest engineer likely to finish.
  low: the local model first, cloud plans kept for later.

The result is an ordered ladder. ORION says whom it chose and why. An engineer that fails its checks twice, hits its
limit or is unavailable is taken off the ladder and the next one continues with the work so far. When the local
model takes a job that is not small, a cloud model may be delegated only the plan. `coding_choice` reports the
decision for a request without starting it. Only the real running service writes the record; tests and private
test copies do not.

The local model working on ORION itself now follows a fixed method (`orion/localcoding.py`, `orion/localworker.py`):
project map and a worked example in the planning prompt; `search` and `outline` actions; one file per step; every
edit of a .py/.js/.json file syntax-checked and refused if it would break a working file; the quick self-test after
every step, one targeted fix, then the step is undone; re-planning of the remaining work after a failed step; a
review of the final diff against the request. Unfinished steps fail the local attempt (and hand the job over)
instead of being reported as done.

Limits that remain: the local model still cannot run commands of its own choosing, ORION runs a fixed set of checks;
the size estimate is a heuristic and can be wrong; usage figures are as fresh as the last provider report; a small
model's review of its own diff is weak evidence, the self-test and HUD browser checks are the real gate.

Incidents (`orion/incidents.py`, `data/incidents.jsonl`): failed turns, failed tools, rejected answers and failed
coding jobs are recorded with their error. After a failed turn or tool the quick self-test runs once (at most every
30 minutes) and its result is attached. `what_went_wrong` lists them; "fix that error" / "fix incident <id>" starts
a self-development job whose brief carries the evidence and requires a failing regression test before the fix.
Nothing is repaired without that request.
