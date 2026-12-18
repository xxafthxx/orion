# Durable coding progress and active-time budget

Coding checkpoints now retain the announced plan, latest activity, recent progress events, verification
results, final result and budget usage, in addition to the existing project, provider/model, revisions and
isolated-checkout path. Progress writes are throttled to once per two seconds; stages, completion and worker
exit force a checkpoint. Existing jobs.db records remain readable without a migration or data reset.

Task status reports saved completed/failed/cancelled jobs from the previous 24 hours when they are no longer
in the live registry. Saved interrupted jobs show their last observed stage and verification evidence and
remain explicitly NOT RUNNING. Recovery still requires an explicit request and starts a new transaction;
it does not automatically replay tools, restore a process or prove that planned steps were completed.

engineers.job_timeout_minutes defaults to 45. This is cumulative active wall time for a coding job, including
workers and verification; pauses and clarification waits are excluded. Revisions do not replenish the budget.
Exhaustion requests terminal cancellation through the existing process controller, never a provider fallback
or an automatic retry. Self-development retains its rollback handling. Continuing requires an explicit new
job, with a fresh budget. The saved budget is accurate at its last checkpoint, not an exact crash-time ledger.
This is not provider token/spend metering and is not a general dependency-aware workflow engine.

Progress records remain local in data/jobs.db and may include project paths and job details, as do existing
brief/revision recovery records. No new cloud telemetry or framework was added.
