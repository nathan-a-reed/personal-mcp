/**
 * Checks a deployed MCP API the way a client first meets it: the protected
 * resource metadata names the API's /mcp URL, an unauthenticated MCP call
 * is challenged with a pointer to that metadata, and, given the Claude
 * client ID, sign-in starts the way Claude starts it.
 *
 * Usage: node scripts/smoke-test.ts https://<api-domain>/mcp [<claude-client-id>]
 */

const [mcpUrl, clientId] = process.argv.slice(2);
if (!mcpUrl) {
  throw new Error('Usage: node scripts/smoke-test.ts <mcp-url> [<claude-client-id>]');
}

interface ResourceMetadata {
  resource?: unknown;
  authorization_servers?: unknown;
  scopes_supported?: unknown;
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
let metadata: ResourceMetadata = {};
if (metadataResponse.status !== 200) {
  failures.push(`GET ${metadataUrl} returned ${String(metadataResponse.status)}, not 200.`);
} else {
  metadata = (await metadataResponse.json()) as ResourceMetadata;
  if (metadata.resource !== mcpUrl) {
    failures.push(`Metadata resource is ${JSON.stringify(metadata.resource)}, not ${mcpUrl}.`);
  }
}

/**
 * Starts sign-in as Claude does: the scopes from the resource metadata, PKCE,
 * and the MCP URL as the OAuth `resource`. Cognito answers a request it would
 * refuse by redirecting to the callback with an error instead of to its login page.
 */
async function checkSignInStarts(id: string, resource: string): Promise<void> {
  const [issuer] = Array.isArray(metadata.authorization_servers)
    ? (metadata.authorization_servers as unknown[])
    : [];
  if (typeof issuer !== 'string') {
    failures.push('The resource metadata names no authorization server.');
    return;
  }
  const discovery = await fetchWhenReachable(`${issuer}/.well-known/openid-configuration`);
  const { authorization_endpoint: endpoint } = (await discovery.json()) as {
    authorization_endpoint?: unknown;
  };
  if (typeof endpoint !== 'string') {
    failures.push(`${issuer} publishes no authorization endpoint.`);
    return;
  }
  const scopes = Array.isArray(metadata.scopes_supported) ? metadata.scopes_supported : [];
  const authorizeUrl = new URL(endpoint);
  authorizeUrl.search = new URLSearchParams({
    response_type: 'code',
    client_id: id,
    redirect_uri: 'https://claude.ai/api/mcp/auth_callback',
    scope: scopes.join(' '),
    state: 'smoke-test',
    // Any valid S256 challenge will do; the flow never reaches the token exchange.
    code_challenge: 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    code_challenge_method: 'S256',
    resource,
  }).toString();
  const response = await fetchWhenReachable(authorizeUrl.toString(), { redirect: 'manual' });
  const location = response.headers.get('location') ?? '';
  const redirect = location ? new URL(location, authorizeUrl) : undefined;
  if (response.status !== 302 || !redirect || redirect.searchParams.has('error')) {
    const reason = redirect?.searchParams.get('error_description') ?? location;
    failures.push(`Sign-in did not start (${String(response.status)}): ${reason}`);
  }
}

if (clientId) {
  await checkSignInStarts(clientId, mcpUrl);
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
