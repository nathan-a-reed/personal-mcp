import { Validations, type App } from 'aws-cdk-lib';
import { AwsSolutionsChecks } from 'cdk-nag';
import { stageName, type EnvironmentName, type PersonalMcpConfig } from './config.ts';
import { PersonalMcpStage } from './stages/personal-mcp-stage.ts';

export type PersonalMcpApp = Partial<Record<EnvironmentName, PersonalMcpStage>>;

/** Adds a stage for each environment that has an account ID. */
export function addPersonalMcp(app: App, config: PersonalMcpConfig): PersonalMcpApp {
  Validations.of(app).addPlugins(new AwsSolutionsChecks(app, { verbose: true }));

  const stages: PersonalMcpApp = {};
  for (const [environment, account] of Object.entries(config.accounts) as [
    EnvironmentName,
    string,
  ][]) {
    stages[environment] = new PersonalMcpStage(app, stageName(environment), {
      env: { account, region: config.region },
      environment,
      config,
    });
  }
  return stages;
}
