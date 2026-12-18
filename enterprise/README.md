# ORION Enterprise

Finds business opportunities, makes them prove themselves, and keeps the record. Separate from the assistant in
`orion/`: own database (`data/enterprise/`), own port, no shared code. Read-only and simulation-only: it cannot
pay, trade, post or send.

- `reports/` (kept out of the public repository): what was measured, by date.

## Use

```
.venv\Scripts\python.exe -m enterprise dashboard          # prints and opens http://127.0.0.1:8795/#key=... (new key per run)
.venv\Scripts\python.exe -m enterprise status             # stages, money, approvals waiting, next actions
.venv\Scripts\python.exe -m enterprise rank               # opportunities by ranked score
.venv\Scripts\python.exe -m enterprise show <slug>        # one opportunity with evidence and experiments
.venv\Scripts\python.exe -m enterprise media --register   # outlier scan of the seeded YouTube channels
.venv\Scripts\python.exe -m enterprise quant collect --minutes 120   # record order books (read-only)
.venv\Scripts\python.exe -m enterprise quant cross        # replay them with fees
.venv\Scripts\python.exe -m enterprise quant funding      # two years of funding payments, replayed
.venv\Scripts\python.exe -m enterprise ventures [--llm]   # public statements of pain, grouped
.venv\Scripts\python.exe -m enterprise apply ops.json --actor <name>   # how an agent session writes research
.venv\Scripts\python.exe -m enterprise work               # the night shift (ORION normally starts this itself)
.venv\Scripts\python.exe -m enterprise stop "reason"      # halt everything; resume from the dashboard
.venv\Scripts\python.exe -m enterprise audit              # verify the audit chain
.venv\Scripts\python.exe -m enterprise owner-passphrase   # the owner's proof for grants (type it yourself)
.venv\Scripts\python.exe -m unittest enterprise.tests.test_enterprise
```

## With ORION

ORION starts the night shift when it starts, reads out what it finds, and serves this dashboard at
`http://127.0.0.1:8790/enterprise/` ("open the business dashboard"). Ask it "how are the businesses doing", "look
into selling X", "scan YouTube for video ideas", "check the arbitrage numbers", "have an expert challenge the top
idea", "research the next idea". Between 01:00 and 07:00 it also does those last two by itself, at most twice a
night (`enterprise.night_research` in ORION's `config.yaml`), and tells you in the morning. It cannot approve
anything: that is done on the dashboard. Switches are in ORION's `config.yaml` under
`enterprise:`; the jobs and their intervals are in `enterprise/config.yaml` under `work:`.
`scripts\test_business.py` tests the link; `scripts\accessibility_scan.py` is the shop measurement.

## How the engine gets new abilities

`abilities.request(what, why, wanted_by)` files a gap. It is `queued` (ORION builds it at night through its own
self-development, two tries at most) or `needs_owner` (it touches a boundary: never built on ORION's initiative).
Research files one through the `missing_ability` field of its answer; the night shift files one when a job fails three
times running. The dashboard shows them all.

## Rules for anyone (person or agent) adding to it

- Every outbound request goes through `guard.get` (GET, allow-listed hosts in `config.yaml`). Do not add a
  function that posts, pays, signs in or sends.
- Every change to an opportunity goes through `registry`; stages move only through `registry.advance`.
- Evidence gets the grade its kind allows. An influencer's figure is a `claim`. A simulation's profit goes in
  the ledger as `simulated`.
- An experiment is written down (hypothesis, pass line, abandon line) before it runs.
- Do not install packages into `.venv` for this (CCXT and the quant frameworks get their own environment).
- Do not add tools to the assistant for this without measuring the prompt budget (see CLAUDE.md), and never one
  that grants an approval or lifts the stop switch.
- A night-shift job is a function in `worker.py` listed in `JOBS` with an interval under `work:`. One that uses the
  language model goes in `QUIET_ONLY`.
- New department: one module in `departments/` with a scan that returns measurements and registers them.

`apply` takes a JSON list of operations: `create`, `add_evidence`, `set_record`, `set_scores`, `challenge`,
`propose_experiment`, `start_experiment`, `finish_experiment`, `advance`, `lesson`, `ledger`, `request_approval`.
Each item is `{"op": "<name>", ...that function's arguments}`; the `--actor` is recorded on all of them.
