#!/usr/bin/env node
import {recoveryNotice} from "./sdk/js/decoy.js";
import {checkAlert} from "./sdk/js/alerts.js";

const args = process.argv.slice(2);
if (args.length > 1 || (args.length && args[0] !== "--require-webhook")) {
  console.error("Usage: paxarc-test-alert [--require-webhook]");
  process.exitCode = 2;
} else {
  try {
    const service = process.env.PAXARC_SERVICE || "paxarc-test";
    const path = process.env.PAXARC_PATH || "/alert-test";
    if (!/^[a-zA-Z0-9_.-]{1,80}$/.test(service)) throw new Error("Invalid service");
    recoveryNotice(path);
    const status = await checkAlert(service, path, process.env.PAXARC_WEBHOOK || undefined);
    if (status === null) {
      console.log("Local log only. PAXARC_WEBHOOK is unset.");
      if (args.length) process.exitCode = 1;
    } else if (status >= 200 && status < 300) {
      console.log("Webhook accepted test (HTTP " + status + "). Confirm the event ID at the destination.");
    } else {
      console.error("Webhook rejected test (HTTP " + status + ").");
      process.exitCode = 1;
    }
  } catch {
    console.error("Alert test failed. Check server settings and HTTPS connectivity.");
    process.exitCode = 1;
  }
}
