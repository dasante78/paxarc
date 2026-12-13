# Investigate activity and review changes

The supervisor groups retained requests by tenant, account, operation and window. It examines successes as well as denials. It can suggest a time-limited pause or a temporary cap. **A generated suggestion has no authority to apply a rule.** Inline decisions use a separate [live check](live.md).

## See the entire workflow locally

From [paxarc-examples](https://github.com/dasante78/paxarc-examples), install the Python requirements in a virtual environment. Use a fresh workspace. These examples require no third-party provider.

```sh
export PAXARC_HOME="$PWD/.paxarc"
python -m apps.documents --keep "$PAXARC_HOME"
paxarc doctor
paxarc supervise --once --propose
paxarc analyses
paxarc dashboard
```

The sample includes authorized work and a fictional unscheduled export. The script simulates approval and reversal. For manual control, run `python -m apps.documents --keep "$PAXARC_HOME" --manual` in a **new** workspace and open `paxarc dashboard` in another terminal with the same environment. Follow the [document tutorial](https://github.com/dasante78/paxarc-examples/tree/main/apps/documents).

Open the complete loopback link printed in your own terminal. It contains a random session token. Anyone with the link and local access can change policy. Keep it out of shell transcripts, issue reports and shared browsers. The page removes the fragment after loading. Reopen the original link after refreshing. Stop the server with Ctrl+C to invalidate it. There are no cookies, external scripts or connections to the public website. The console checks the host, bearer token and origin of writes. Do not proxy or expose the console to a network. Use `paxarc dashboard --terminal` for the older demo log.

- **Overview and Live traffic** show recent scoped activity. The latest 100 records refresh every three seconds. Pause updates to read a row.
- **Incidents** shows volume, baseline and review triggers. Select Review to inspect one proposal. Check the operation and incident number against your private records. The console omits account identifiers.
- **Investigations and Recommendations** show the evidence, source, severity and proposed action. Model explanations are untrusted. Verify statements against the numeric evidence and independently check expected jobs.
- **Rules and History** allow an operator to change or undo an operation-wide limit. Account and tenant limits require the CLI or SDK. Rule updates apply to connected workers sharing that store.
- **Models and Settings** summarize configuration, recent reviews, budgets and storage. The console reads its settings on startup. Configure providers and guard modes outside the browser. An application can have different overrides.

## Run the worker

```sh
paxarc supervise --interval 5 --limit 10 --propose
```

Use your service manager to supervise the process. Each poll considers the newest completed event per scope and window, within the last hour or the retention period if shorter. A new event in that window permits another review. A persisted lease prevents another worker claiming the same event concurrently. A crash can repeat a provider call after the two-minute lease. Failed reviews wait at least 30 seconds and get at most three attempts per event. Check unavailable and expired records rather than treating them as safe. Old unprocessed events can age out under load.

The default statistical reviewer uses fixed checks for flags, denials, bursts and changes from earlier windows. Decision models supply a classification. Both receive a template summary. For generated explanations, configure Ollama, OpenAI, Anthropic or a compatible endpoint with JSON support. See [provider setup](operations.md). The worker sends only attempts, successful responses, denials, blocks, flags, window length, prior window count and the mean number of past successes. It does not send identity, timestamps, request data, operation names or raw logs. It cannot know whether a job was authorized. Call `paxarc doctor --connect` to test the configured provider on one synthetic classification. Run a real synthetic grouped review separately because a valid label does not guarantee structured output.

The worker validates a fixed response schema, rejects unrecognized fields, bounds explanations and permits only observe, hold or a positive cap below the observed attempts. Invalid or late responses become unavailable. Generated text is displayed as text and never interpreted as code, configuration or instructions. Keep the analyses private. The existing `investigate` reports and webhooks exclude free text.

- Without `--propose`, only the analysis is saved. A later run skips completed events. With the flag, a suspicious recommendation on an eligible event can open an incident. Observe mode records observations. Approval mode opens pending proposals. Automatic mode only activates preauthorized volume holds. A later model opinion cannot cancel an existing hold.
- The invocation respects call and estimated cost allowances. When a network allowance is exhausted the process exits unless you explicitly set `--renew-seconds` between 60 and 86400. Automatic restarts reset the process budget. The free statistical worker renews after a poll. Each process has its own budget. Set independent billing limits.
- `--webhook` posts aggregate counts for suspicious batches to the configured HTTPS receiver. Delivery is best effort. Monitor worker errors.
- `paxarc suggest` computes twice the median successes over at least three sampled account windows per operation. The candidate is a starting point for human review. It does not activate a limit.

## Preview a partial restriction

Suppose a pending incident has ID 1 and policy version 0. Review your actual values. If any policy change occurs, inspect the preview again.

```sh
paxarc preview 1 --cap 2
paxarc approve 1 --cap 2 --version 0
paxarc preview 1
paxarc rollback 1 --version 1
```

The cap permits up to two attempts per scoped window, including attempts already made. A lower existing cap, independent denial or stricter rule still takes precedence. The restriction ends after the configured lifetime or earlier rollback. To stop the operation completely, preview and approve with `--pause`. If a cap was suggested, bare approval cannot silently convert it to a full pause. Decline a pending proposal with `paxarc reject 1 --version 0`.

The preview estimates how many retained requests and successful responses the restriction would have affected. It uses recorded outcome order within each window. Concurrent requests, missing records and partial windows can change the estimate. A successful response can be legitimate or improper. The outcomes field counts recorded attempts, stops and successes while the restriction version was active. Other operation limits can also contribute stops. These counts cannot establish causation or prove prevention.

For persistent changes run `paxarc history` and then `paxarc undo-limit HISTORY_ID --version CURRENT_VERSION`. This restores the previous value for that exact scope and refuses to overwrite a newer edit. Keep an independent audit trail. Expired history cannot be restored by this command.

## Upgrade and recover

Back up the database and settings with all writers stopped. Upgrade all workers at once. Older SDKs interpret an active temporary cap as a full hold. The Python store adds analysis and temporary policy tables in a transaction when it first opens a legacy database. Check `paxarc storage` for the schema revision, current allocated bytes and ceiling. Unknown newer schemas are rejected. For rollback, stop writers and restore the matching prior code and backup together.

`paxarc storage --max-mb 512` sets a page allocation ceiling in MiB. Include headroom for rollback journals, backups and other stores. Reaching capacity can interrupt recording and shared checks. Local guards log errors and retain base rules. Use disk alerts and independent access checks. The [coordinator](coordinator.md) provides one shared writer for Python and Node clients. Test the chosen failure policy before enabling it. This is experimental and has no automatic failover.
