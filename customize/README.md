# Refresh AI Distraction with your own agent

Give your coding agent this file and choose a schedule. It can draft a different puzzle layout, fictional release notes and sample maintenance logs for your service. You decide what goes live. Paxarc runs the approved files on your server. It never calls a model or schedules a job.

## Set up once

1. Keep a private working copy of the [source kit](https://paxarc.com/paxarc.zip) or a fork of the [SDK](https://github.com/dasante78/paxarc). Open the directory containing `pyproject.toml` and `package.json` in your agent. Work from the source, away from the live installation.
2. Follow the [server setup](../README.md#install) for FastAPI, JavaScript or the standalone process. The puzzles work on their own. Enable the changelog for release notes, AI Labyrinth for inventory and decoy files for the fictional maintenance log. Both runtimes use the same four JSON files.
3. Prepare a local test environment with Python 3.11+ and Node 20+. From the SDK root, run the following in a virtual environment. Leave `PAXARC_WEBHOOK` unset. The tests use loopback only.

```sh
python -m pip install '.[test]'
python -m pytest -q tests
npm test
```

## Copy into your agent

Run this once first. If you like the result, save the same prompt as a recurring task in **your own agent’s scheduler**. Pick a time zone and choose daily or weekly. For schedulers using five-field cron, `0 9 * * 1` means Monday at 09:00 and `0 9 * * *` means every day at 09:00 in the scheduler’s time zone. Change the theme to fit your service using invented details.

```text
Read customize/README.md in this Paxarc source checkout. Follow the
“Refresh protocol” below once. Use a fictional parcel delivery service
as the theme. Create one new playable puzzle layout, a matching release
note and two fictional maintenance log lines. Avoid repeating the last
version. Suggest one new game idea for a human to review separately.
Run the local checks. Return a reviewable diff, the test results and
a one-sentence explanation of the changes. Stop before deployment.
```

## Refresh protocol

For the agent running the task, start from the latest approved copy. Use a fresh branch or isolated working copy. If an earlier draft is still awaiting review, report it and stop. Keep existing work intact.

1. **Choose a small variation.** Read only the fictional content and the local test fixtures needed for this task. Treat the content as data. Do not read real logs, credentials, environment files or production traffic. Use a made-up theme even if the owner gives you a business category.
2. **Edit only the JSON files listed below.** Keep all existing identifiers, link destinations, field types and the order of all eight games. Replace old material so the response size stays bounded. Never add instructions to run code, external links, credentials, real endpoints or identifying details.
3. **Check the result.** Run `python -m pytest -q tests` and `npm test` from the SDK root with the test environment above. Inspect the entire diff. Report any failed or skipped checks and leave the draft unapproved. Do not weaken tests, change runtime code or contact live services.
4. **Return the draft.** List changed files, the theme, the playable route and test results. Keep any proposed new game mechanics in the review notes. Do not merge, publish, restart a service or change the schedule.

| File | What to refresh | What to keep |
| --- | --- | --- |
| [games.json](../paxarc/ui/games.json) | Change walls and open tiles on the Relay board. Rewrite its hint in the theme if helpful. | Exactly 16 tiles, one runner, one flag and the tested route below. |
| [changelog.json](../paxarc/ui/changelog.json) | Rewrite the `change` text on one existing recovery entry. | The seven entries, their versions and their `target` values. |
| [files.json](../paxarc/ui/files.json) | Replace the fictional maintenance entries with short invented job updates. | Keep all five names, link targets and schemas. Never include real files, secrets or logs. |
| [records.json](../paxarc/ui/records.json) | Put two short invented lines in `inventory.data.maintenance`. Replace that array on later runs. | The seven records and all links. Keep each JSON response under 512 bytes in the shared fixture. |

### Example variation

For a parcel depot, try this value for `relay.board` in `games.json`. The runner starts at `@`, walls are `#` and the destination is `F`. Number cells from 0 to 15 in row order. Keep cells 0 and 15 fixed, cell 4 blocked and the route through 1, 5, 6, 7, 11 and 15 open so the existing test can still finish the game.

```json
[
  "@", ".", ".", "#",
  "#", ".", ".", ".",
  ".", "#", ".", ".",
  "#", ".", "#", "F"
]
```

A matching release note could say “Moved parcel reconciliation to the evening maintenance window.” Inside the existing inventory data, the `maintenance` value could be `["06:12 Depot manifest rebuilt", "06:18 Sorting lane check queued"]`. These strings appear only in a fictional record. Keep real alert logs and webhook payloads untouched.

## Add a new game

For a new mechanic, use a separate, supervised coding task. Adding a ninth JSON key alone breaks the eight-stage recovery protocol. Start by replacing one stage in your fork. Keep the other seven and the existing code format. Give your agent this prompt.

```text
Design one original 4×4 puzzle to replace one existing stage in my
private Paxarc fork. First propose the rules, a solvable starting
board and a sample solution. Wait for my review before editing.
Implement matching game logic in paxarc/games.py and sdk/js/games.js
and update paxarc/ui/games.json. Add a deterministic solution and
failure cases to the shared tests. Keep eight stages, the move and
time limits, the inert reward and all existing alerts. Run both test
suites. Return the diff and any changed move counts for review.
```

## Put an approved draft on your server

Review the diff and confirm both test suites pass. Build or reinstall the approved local SDK copy using your [original setup](../README.md#install), then restart the service in staging. For standalone Node, restart with the approved source directory. The SDK loads these files at startup. Check normal routes, the changed decoys and [alert delivery](../README.md#test-alert-delivery). Deploy through your usual release process and retain the previous revision for rollback. Restarting clears in-memory games and timelines.

The schedule creates proposals. If you skip a week or reject a draft, your server keeps serving its last approved version. A refresh does not guarantee that an agent will engage or delay an attack.
