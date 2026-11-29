/**
 * Checks a deployed MCP API the way a client first meets it: the protected
 * resource metadata names the API's /mcp URL, and an unauthenticated MCP call
 * is challenged with a pointer to that metadata.
 *
 * Usage: node scripts/smoke-test.ts https://<api-domain>/mcp
 */

const [mcpUrl] = process.argv.slice(2);
if (!mcpUrl) {
  throw new Error('Usage: node scripts/smoke-test.ts <mcp-url>');
}

const metadataUrl = new URL('/.well-known/oauth-protected-resource/mcp', mcpUrl).toString();
const failures: string[] = [];

// A newly created record can take a moment to resolve, so network errors are retried;
// any HTTP response is final.
const attempts = 8;
const retryDelayMs = 15_000;
async function fetchWhenReachable(url: string, init?: RequestInit): Promise<Response> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await fetch(url, init);
    } catch (error) {
      if (attempt === attempts) {
        throw error;
      }
      console.log(`${url} is not reachable yet (attempt ${String(attempt)}); retrying.`);
      await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
    }
  }
}

const metadataResponse = await fetchWhenReachable(metadataUrl);
if (metadataResponse.status !== 200) {
  failures.push(`GET ${metadataUrl} returned ${String(metadataResponse.status)}, not 200.`);
} else {
  const metadata = (await metadataResponse.json()) as { resource?: unknown };
  if (metadata.resource !== mcpUrl) {
    failures.push(`Metadata resource is ${JSON.stringify(metadata.resource)}, not ${mcpUrl}.`);
  }
}

const challenge = await fetchWhenReachable(mcpUrl, {
  method: 'POST',
  headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream' },
  body: JSON.stringify({
    jsonrpc: '2.0',
    id: 1,
    method: 'initialize',
    params: {
      protocolVersion: '2025-11-25',
      capabilities: {},
      clientInfo: { name: 'smoke-test', version: '1' },
    },
  }),
});
const authenticate = challenge.headers.get('www-authenticate') ?? '';
if (challenge.status !== 401) {
  failures.push(`Unauthenticated POST ${mcpUrl} returned ${String(challenge.status)}, not 401.`);
} else if (!authenticate.includes(`resource_metadata="${metadataUrl}"`)) {
  failures.push(`The 401 challenge does not point to ${metadataUrl}: ${authenticate}`);
}

if (failures.length > 0) {
  console.error(failures.join('\n'));
  process.exit(1);
}
console.log(`Smoke test passed for ${mcpUrl}.`);
