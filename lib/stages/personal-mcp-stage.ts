import { Stage, type StageProps } from 'aws-cdk-lib';
import type { Construct } from 'constructs';
import { stackName, stackTags, type EnvironmentName, type PersonalMcpConfig } from '../config.ts';
import { ApiStack } from '../stacks/api-stack.ts';
import { AuthStack } from '../stacks/auth-stack.ts';

export interface PersonalMcpStageProps extends StageProps {
  readonly environment: EnvironmentName;
  readonly config: PersonalMcpConfig;
}

/** The application's stacks for one environment. */
export class PersonalMcpStage extends Stage {
  public readonly auth: AuthStack;
  public readonly api: ApiStack;

  constructor(scope: Construct, id: string, props: PersonalMcpStageProps) {
    super(scope, id, props);
    const { environment, config } = props;
    const environmentConfig = config.environments[environment];

    this.auth = new AuthStack(this, 'Auth', {
      stackName: stackName(environment, 'Auth'),
      tags: stackTags(config, environment),
      terminationProtection: environmentConfig.retainData,
      environmentConfig,
      claudeCallbackUrls: config.claudeCallbackUrls,
      mcpScope: config.mcpScope,
      signUpAllowlist: config.signUpAllowlist,
    });

    this.api = new ApiStack(this, 'Api', {
      stackName: stackName(environment, 'Api'),
      tags: stackTags(config, environment),
      userPoolId: this.auth.userPool.userPoolId,
      clientId: this.auth.claudeClient.userPoolClientId,
      requiredScope: this.auth.mcpScope,
      logRetention: environmentConfig.logRetention,
      throttle: config.apiThrottle,
      alarmEmail: config.alarmEmail,
      preSignUpFunction: this.auth.preSignUpFunction,
    });
  }
}
