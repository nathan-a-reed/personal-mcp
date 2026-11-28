import { describe, expect, it } from 'vitest';
import { loadConfig } from '../lib/config.ts';
import { exampleAccounts, exampleVariables } from './fixtures.ts';

describe('loadConfig', () => {
  it('reads the account ID of each environment', () => {
    const config = loadConfig(exampleVariables);

    expect(config.accounts).toEqual({ test: exampleAccounts.test, prod: exampleAccounts.prod });
  });

  it('leaves out environments whose account ID is unset or blank', () => {
    const config = loadConfig({ TEST_ACCOUNT_ID: exampleAccounts.test, PROD_ACCOUNT_ID: '  ' });

    expect(config.accounts).toEqual({ test: exampleAccounts.test });
  });

  it('rejects an account ID that is not 12 digits', () => {
    expect(() => loadConfig({ PROD_ACCOUNT_ID: '7777-8888-9999' })).toThrow(
      'PROD_ACCOUNT_ID must be a 12-digit AWS account ID.',
    );
  });
});
