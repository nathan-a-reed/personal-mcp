import { describe, expect, it } from 'vitest';
import { loadConfig } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleVariables } from './fixtures.ts';

describe('cdk-nag', () => {
  // `cdk synth` without a stack selector skips validation of stacks inside stages,
  // so this test is what catches findings before a deploy does.
  it('reports no unacknowledged findings in any stage', () => {
    const app = createTestApp();
    addPersonalMcp(app, loadConfig(exampleVariables));

    expect(() => app.synth()).not.toThrow();
  });
});
