import { RetentionDays } from 'aws-cdk-lib/aws-logs';

export type EnvironmentName = 'test' | 'prod';

/** Who sends the user pool's verification and recovery email. */
export type UserPoolEmailConfig =
  | { readonly sender: 'cognito' }
  | {
      readonly sender: 'ses';
      /** Sender address; its domain must be the verified SES identity. */
      readonly fromAddress: string;
      /** Foundation SSM parameter holding the SES identity ARN. */
      readonly identityArnParameter: string;
    };

/** Settings that differ between environments. */
export interface EnvironmentConfig {
  /** Keep stateful resources if their stack is deleted. */
  readonly retainData: boolean;
  readonly userPoolEmail: UserPoolEmailConfig;
  readonly logRetention: RetentionDays;
}

/** Foundation SSM parameters that describe the account's hosted zone. */
export interface HostedZoneParameters {
  readonly zoneId: string;
  readonly zoneName: string;
}

/**
 * Where the application is served, relative to the account's hosted zone:
 * the API at `<apiLabel>.<zone>` and the sign-in pages at `<signInLabel>.<apiLabel>.<zone>`.
 */
export interface DomainConfig {
  readonly zoneParameters: HostedZoneParameters;
  readonly apiLabel: string;
  readonly signInLabel: string;
}

/**
 * The OAuth scope MCP clients request. Cognito names it `<identifier>/<scopeName>`,
 * where the identifier is the MCP URL (ADR 0009).
 */
export interface McpScopeConfig {
  readonly scopeName: string;
}

export interface PersonalMcpConfig {
  /** Value of the `Project` tag. */
  readonly project: string;
  /** Value of the `Repository` tag. */
  readonly repository: string;
  readonly region: string;
  /**
   * Account IDs for the environments to synthesize. An environment without an
   * account ID is left out of the app, so a deployment can never target an
   * account it was not given.
   */
  readonly accounts: Readonly<Partial<Record<EnvironmentName, string>>>;
  readonly environments: Readonly<Record<EnvironmentName, EnvironmentConfig>>;
  readonly domain: DomainConfig;
  /** OAuth callback URLs of Claude's hosted apps (web, desktop, and mobile). */
  readonly claudeCallbackUrls: readonly string[];
  readonly mcpScope: McpScopeConfig;
  /** Steady-state requests per second and burst allowed by API Gateway. */
  readonly apiThrottle: { readonly rateLimit: number; readonly burstLimit: number };
  /** Address that receives alarm notifications, from `ALARM_EMAIL`. Personal data, kept out of source. */
  readonly alarmEmail: string;
  /**
   * Addresses that may sign up, from `SIGNUP_ALLOWLIST` (comma-separated),
   * lowercased. Personal data, kept out of source.
   */
  readonly signUpAllowlist: readonly string[];
}

export const accountIdVariables: Readonly<Record<EnvironmentName, string>> = {
  test: 'TEST_ACCOUNT_ID',
  prod: 'PROD_ACCOUNT_ID',
};

const environmentNames = Object.keys(accountIdVariables) as EnvironmentName[];

const stageNames: Readonly<Record<EnvironmentName, string>> = {
  test: 'Test',
  prod: 'Prod',
};

type Variables = Readonly<Record<string, string | undefined>>;

function readAlarmEmail(variables: Variables, needed: boolean): string {
  const value = variables.ALARM_EMAIL?.trim() ?? '';
  if (!value) {
    if (needed) {
      throw new Error('ALARM_EMAIL must be set to synthesize an environment.');
    }
    return '';
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) {
    throw new Error('ALARM_EMAIL must be an email address.');
  }
  return value;
}

const emailPattern = /^[^\s@,]+@[^\s@,]+\.[^\s@,]+$/;

function readSignUpAllowlist(variables: Variables, needed: boolean): string[] {
  const addresses = (variables.SIGNUP_ALLOWLIST ?? '')
    .split(',')
    .map((address) => address.trim().toLowerCase())
    .filter(Boolean);
  if (addresses.length === 0) {
    if (needed) {
      throw new Error(
        'SIGNUP_ALLOWLIST must list at least one address to synthesize an environment.',
      );
    }
    return [];
  }
  const invalid = addresses.filter((address) => !emailPattern.test(address));
  if (invalid.length > 0) {
    throw new Error(
      `SIGNUP_ALLOWLIST must be comma-separated email addresses; ${String(invalid.length)} entries are not.`,
    );
  }
  return [...new Set(addresses)];
}

function readAccountId(variables: Variables, name: string): string | undefined {
  const value = variables[name]?.trim();
  if (!value) {
    return undefined;
  }
  if (!/^\d{12}$/.test(value)) {
    throw new Error(`${name} must be a 12-digit AWS account ID.`);
  }
  return value;
}

/**
 * Reads account IDs from environment variables. They are kept out of source;
 * CI provides them from GitHub environment variables, and workstation deploys
 * from the shell.
 */
export function loadConfig(variables: Variables): PersonalMcpConfig {
  const accounts: Partial<Record<EnvironmentName, string>> = {};
  for (const name of environmentNames) {
    const accountId = readAccountId(variables, accountIdVariables[name]);
    if (accountId) {
      accounts[name] = accountId;
    }
  }

  return {
    project: 'personal-mcp',
    repository: 'nathan-a-reed/personal-mcp',
    region: 'us-east-1',
    accounts,
    environments: {
      test: {
        retainData: false,
        // The Cognito sender is limited to a few emails a day, which is enough for testing.
        userPoolEmail: { sender: 'cognito' },
        logRetention: RetentionDays.ONE_MONTH,
      },
      prod: {
        retainData: true,
        userPoolEmail: {
          sender: 'ses',
          fromAddress: 'noreply@nathanreed.dev',
          identityArnParameter: '/foundation/ses/identity-arn',
        },
        logRetention: RetentionDays.THREE_MONTHS,
      },
    },
    domain: {
      zoneParameters: {
        zoneId: '/foundation/dns/zone-id',
        zoneName: '/foundation/dns/zone-name',
      },
      apiLabel: 'personal-mcp',
      signInLabel: 'auth',
    },
    claudeCallbackUrls: [
      'https://claude.ai/api/mcp/auth_callback',
      // Anthropic asks connectors to also allow this URL, which may replace the first.
      'https://claude.com/api/mcp/auth_callback',
    ],
    mcpScope: { scopeName: 'mcp' },
    apiThrottle: { rateLimit: 10, burstLimit: 20 },
    alarmEmail: readAlarmEmail(variables, Object.keys(accounts).length > 0),
    signUpAllowlist: readSignUpAllowlist(variables, Object.keys(accounts).length > 0),
  };
}

/** Path of the MCP endpoint on the API domain. */
export const mcpPath = '/mcp';

/**
 * The MCP endpoint's URL, for example `https://personal-mcp.nathanreed.dev/mcp`.
 * Clients send it as the OAuth `resource`, so it is also the resource server identifier.
 */
export function mcpUrl(apiHostName: string): string {
  return `https://${apiHostName}${mcpPath}`;
}

/** Construct ID of the environment's stage, which is also its stack name segment. */
export function stageName(environment: EnvironmentName): string {
  return stageNames[environment];
}

/** Stack name in the `<Project>-<Stage>-<Purpose>` form, for example `PersonalMcp-Test-Auth`. */
export function stackName(environment: EnvironmentName, purpose: string): string {
  return `PersonalMcp-${stageName(environment)}-${purpose}`;
}

/**
 * Tags for every stack. CloudFormation propagates stack tags to the stack's
 * resources, which makes them usable as cost allocation tags.
 */
export function stackTags(
  config: PersonalMcpConfig,
  environment: EnvironmentName,
): Record<string, string> {
  return {
    Project: config.project,
    Environment: environment,
    Repository: config.repository,
  };
}
