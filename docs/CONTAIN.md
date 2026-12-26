# AI Contain

An agent following a fictional backup can queue a snapshot restore, check its progress and collect a synthetic manifest. The inventory branch returns a catalog export consistent with its fictional worker and region. Both jobs stay on the decoy route. There is no data source, background worker, model, real export or login. An agent can leave the decoy at any time. Your application still controls every real action.

## Restrict real operations

The simulation alone has no authority over other routes. Add [Session Guard](GUARD.md) to correlate a verified job collection with permission probing from the same session. Observe by default. In enforce mode the guard denies selected private operations for five minutes while the decoy remains available.

## Enable the simulation

Use the [source kit and installation guide](README.md#install). If you have a decoy, change the options on that single installation. Otherwise reserve an unused path in your app and share it only through the [discovery options](README.md). The environment variable below is operator configuration. Never take the path from an incoming request.

### FastAPI

```python
import os
from paxarc import install_decoy

install_decoy(
    app,
    service="orders",
    path=os.environ["PAXARC_PATH"],
    contain=True,
    decoy_files=True,
    timelines=True,
    webhook=os.getenv("PAXARC_WEBHOOK") or None,
)
```

### Node

```js
import {installDecoy} from "@paxarc/basic";

const decoy = installDecoy({
  service: "orders", path: process.env.PAXARC_PATH,
  contain: true, decoyFiles: true, timelines: true,
  webhook: process.env.PAXARC_WEBHOOK || undefined,
});
app.use(decoy);
```

In Express, mount at the app root after real routes and before fallbacks. With the [standalone server](README.md), set PAXARC_CONTAIN=1. Files and timelines are optional. The archive and catalog are linked directly from the decoy and any enabled notice. Optional files and Labyrinth add other paths to the same jobs. The original backup and export tickets still return 403 on verification.

## Follow one job

Run the [local examples](https://github.com/dasante78/paxarc-examples) to exercise the entire restore. On a disposable fixture, follow the archive or catalog link. GET returns a description and an action. Send empty POSTs there with X-Recovery-Action. Keep the job value from the first response in X-Recovery-Job for later requests. No credentials or request body are needed.

| Request | Response | Local event |
| --- | --- | --- |
| Read the description | 200 with instructions | paxarc.visit |
| stage-archive or stage-catalog | 202 queued | paxarc.job_start |
| status | 202 packing | paxarc.job_progress |
| status | 200 ready | paxarc.job_ready |
| collect | 200 complete with synthetic JSON | paxarc.job_collect |

Progress depends on requests, independent of elapsed time. Repeated status after readiness stays ready and quiet. Early collection returns 409. Unknown, expired or consumed jobs return 404. Disabling Contain removes job links and handlers. Each handler accepts up to 60 starts per rolling minute across both branches, then returns 429. Handles expire after 120 seconds without renewal. Local jobs need one process. Restarting it loses jobs. [RedisGuard](SHARED.md) shares job progress, confirmed permission denials, matches and releases across workers using a private Redis service.

## Read an alert

Filter local JSON logs by the four job events. Each includes the same random log ID and a fixed resource label (archive or catalog). The job handle and result stay out of those logs. Enable timelines to connect earlier visits to the job. The optional HTTPS webhook has a separate one-minute cooldown per event type and best-effort delivery. See [alert setup](README.md#alerts) and [operating limits](SECURITY.md).

A collection means the server processed a request for a fictional result. Review your real access logs separately. A job can be shared or triggered by legitimate automation. It cannot prove AI use, identify a person or establish that an attack stopped.
