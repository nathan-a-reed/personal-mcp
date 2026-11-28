import { Stage, type StageProps } from 'aws-cdk-lib';
import type { Construct } from 'constructs';
import type { EnvironmentName } from '../config.ts';

export interface PersonalMcpStageProps extends StageProps {
  readonly environment: EnvironmentName;
}

/** The application's stacks for one environment. */
export class PersonalMcpStage extends Stage {
  public readonly environment: EnvironmentName;

  constructor(scope: Construct, id: string, props: PersonalMcpStageProps) {
    super(scope, id, props);
    this.environment = props.environment;
  }
}
