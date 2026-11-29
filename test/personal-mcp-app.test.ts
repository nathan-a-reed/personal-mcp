import { describe, expect, it } from 'vitest';
import { loadConfig } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleAccounts, exampleVariables } from './fixtures.ts';

describe('addPersonalMcp', () => {
  it('targets each environment at its own account in us-east-1', () => {
    const stages = addPersonalMcp(createTestApp(), loadConfig(exampleVariables));

    expect(stages.test?.account).toBe(exampleAccounts.test);
    expect(stages.prod?.account).toBe(exampleAccounts.prod);
    expect(stages.test?.region).toBe('us-east-1');
    expect(stages.prod?.region).toBe('us-east-1');
  });

  it('adds no stage for an environment without an account ID', () => {
    const stages = addPersonalMcp(
      createTestApp(),
      loadConfig({ ...exampleVariables, PROD_ACCOUNT_ID: undefined }),
    );

    expect(stages.prod).toBeUndefined();
    expect(stages.test?.stageName).toBe('Test');
  });

  it('deploys the domain stack before the sign-in domain that needs it to resolve', () => {
    const stage = addPersonalMcp(createTestApp(), loadConfig(exampleVariables)).test;

    expect(stage?.auth.dependencies).toContain(stage?.domain);
  });

  it('deploys the memory data stack before the API that uses it', () => {
    const app = createTestApp();
    const stage = addPersonalMcp(app, loadConfig(exampleVariables)).test;
    // References between stacks become dependencies only when the app is synthesized.
    app.synth();

    expect(stage?.api.dependencies).toContain(stage?.data);
  });
});
