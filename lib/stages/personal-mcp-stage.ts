import { Stage, type StageProps } from 'aws-cdk-lib';
import type { Construct } from 'constructs';
import { stackName, stackTags, type EnvironmentName, type PersonalMcpConfig } from '../config.ts';
import { AuthStack } from '../stacks/auth-stack.ts';

export interface PersonalMcpStageProps extends StageProps {
  readonly environment: EnvironmentName;
  readonly config: PersonalMcpConfig;
}

/** The application's stacks for one environment. */
export class PersonalMcpStage extends Stage {
  public readonly auth: AuthStack;

  constructor(scope: Construct, id: string, props: PersonalMcpStageProps) {
    super(scope, id, props);
    const { environment, config } = props;
    const environmentConfig = config.environments[environment];

    this.auth = new AuthStack(this, 'Auth', {
      stackName: stackName(environment, 'Auth'),
      tags: stackTags(config, environment),
      terminationProtection: environmentConfig.retainData,
      environmentConfig,
      claudeCodeCallbackPort: config.claudeCodeCallbackPort,
    });
  }
}
