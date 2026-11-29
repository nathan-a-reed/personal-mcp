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
  /** Prefix of the Cognito domain that serves the sign-in pages. Unique per region. */
  readonly authDomainPrefix: string;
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
  /**
   * Port of Claude Code's local OAuth callback (`claude mcp add --callback-port`).
   * Cognito matches callback URLs exactly, so the port is fixed.
   */
  readonly claudeCodeCallbackPort: number;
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
        authDomainPrefix: 'personal-mcp-test',
      },
      prod: {
        retainData: true,
        userPoolEmail: {
          sender: 'ses',
          fromAddress: 'noreply@nathanreed.dev',
          identityArnParameter: '/foundation/ses/identity-arn',
        },
        authDomainPrefix: 'personal-mcp-prod',
      },
    },
    claudeCodeCallbackPort: 33418,
  };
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
