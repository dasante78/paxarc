// Fetch-standard Web Request/Response adapter for Next.js, Hono, Cloudflare Workers, Bun, Deno, and Remix.
import {installDecoy} from "./decoy.js";

const RECOVERY_HEADERS = new Set([
  "x-recovery-action",
  "x-recovery-round",
  "x-recovery-cell",
  "x-recovery-code",
  "x-recovery-ticket",
  "x-recovery-job",
]);

async function toNodeRequest(request, readBody) {
  if (!request || typeof request.url !== "string" || typeof request.method !== "string") {
    throw new TypeError("Expected a Web Request");
  }
  const parsed = new URL(request.url, "http://localhost");
  const headers = {};
  const headersDistinct = {};
  if (request.headers && typeof request.headers.forEach === "function") {
    request.headers.forEach((value, key) => {
      const lower = key.toLowerCase();
      headers[lower] = value;
      if (RECOVERY_HEADERS.has(lower) && value.includes(",")) {
        headersDistinct[lower] = value.split(",");
      }
    });
  }
  let rawBody;
  if (readBody && request.method.toUpperCase() === "POST" && parsed.searchParams.get("record") === "dungeon") {
    rawBody = request.body != null ? await request.text() : "";
  } else if (request.body != null && !("content-length" in headers)) {
    // Web Request.body can be non-null even when Content-Length was not explicitly set.
    headers["content-length"] = "1";
  }
  return {
    method: request.method.toUpperCase(),
    url: parsed.pathname + parsed.search,
    headers,
    headersDistinct,
    rawBody,
    request,
  };
}

export function createFetchDecoy(options) {
  const handler = installDecoy(options);
  const dungeonEnabled = Boolean(options?.dungeon);
  return async function handleFetchDecoy(request, next) {
    const req = await toNodeRequest(request, dungeonEnabled);
    let status = 200;
    let responseHeaders;
    let response = null;
    let fellThrough = false;

    const res = {
      writeHead(code, hdrs) {
        status = code;
        responseHeaders = hdrs;
      },
      end(body) {
        response = new Response(body ?? null, {status, headers: responseHeaders});
        return response;
      },
    };

    const onNext = () => {
      fellThrough = true;
      return null;
    };

    await handler(req, res, onNext);
    if (fellThrough) {
      return next ? await next(request) : null;
    }
    return response;
  };
}

export const fetchDecoy = createFetchDecoy;
