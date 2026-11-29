import { Stage, type StageProps } from 'aws-cdk-lib';
import type { Construct } from 'constructs';
import { stackName, stackTags, type EnvironmentName, type PersonalMcpConfig } from '../config.ts';
import { ApiStack } from '../stacks/api-stack.ts';
import { AuthStack } from '../stacks/auth-stack.ts';
import { DataStack } from '../stacks/data-stack.ts';
import { DomainStack } from '../stacks/domain-stack.ts';

export interface PersonalMcpStageProps extends StageProps {
  readonly environment: EnvironmentName;
  readonly config: PersonalMcpConfig;
}

/** The application's stacks for one environment. */
export class PersonalMcpStage extends Stage {
  public readonly domain: DomainStack;
  public readonly auth: AuthStack;
  public readonly data: DataStack;
  public readonly api: ApiStack;

  constructor(scope: Construct, id: string, props: PersonalMcpStageProps) {
    super(scope, id, props);
    const { environment, config } = props;
    const environmentConfig = config.environments[environment];

    this.domain = new DomainStack(this, 'Domain', {
      stackName: stackName(environment, 'Domain'),
      tags: stackTags(config, environment),
      domain: config.domain,
    });

    this.auth = new AuthStack(this, 'Auth', {
      stackName: stackName(environment, 'Auth'),
      tags: stackTags(config, environment),
      terminationProtection: environmentConfig.retainData,
      environmentConfig,
      domain: config.domain,
      certificate: this.domain.certificate,
      claudeCallbackUrls: config.claudeCallbackUrls,
      mcpScope: config.mcpScope,
      signUpAllowlist: config.signUpAllowlist,
    });
    this.auth.addStackDependency(
      this.domain,
      'the sign-in domain needs its parent domain to resolve',
    );

    this.data = new DataStack(this, 'Data', {
      stackName: stackName(environment, 'Data'),
      tags: stackTags(config, environment),
      terminationProtection: environmentConfig.retainData,
      retainData: environmentConfig.retainData,
      logRetention: environmentConfig.logRetention,
    });

    this.api = new ApiStack(this, 'Api', {
      stackName: stackName(environment, 'Api'),
      tags: stackTags(config, environment),
      domainName: this.domain.apiDomainName,
      userPoolId: this.auth.userPool.userPoolId,
      clientId: this.auth.claudeClient.userPoolClientId,
      requiredScope: this.auth.mcpScope,
      logRetention: environmentConfig.logRetention,
      throttle: config.apiThrottle,
      alarmEmail: config.alarmEmail,
      preSignUpFunction: this.auth.preSignUpFunction,
      memoryTable: this.data.memoryTable,
      bodiesBucket: this.data.bodiesBucket,
      bodiesAccessPolicy: this.data.bodiesAccessPolicy,
    });
  }
}
