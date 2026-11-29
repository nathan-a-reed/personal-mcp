import { describe, expect, it } from 'vitest';
import { loadConfig } from '../lib/config.ts';
import { exampleAccounts, exampleVariables } from './fixtures.ts';

describe('loadConfig', () => {
  it('reads the account ID of each environment', () => {
    const config = loadConfig(exampleVariables);

    expect(config.accounts).toEqual({ test: exampleAccounts.test, prod: exampleAccounts.prod });
  });

  it('leaves out environments whose account ID is unset or blank', () => {
    const config = loadConfig({ ...exampleVariables, PROD_ACCOUNT_ID: '  ' });

    expect(config.accounts).toEqual({ test: exampleAccounts.test });
  });

  it('requires an alarm address when it synthesizes an environment', () => {
    expect(() => loadConfig({ TEST_ACCOUNT_ID: exampleAccounts.test })).toThrow(
      'ALARM_EMAIL must be set to synthesize an environment.',
    );
  });

  it('rejects an alarm address that is not an email address', () => {
    expect(() => loadConfig({ ...exampleVariables, ALARM_EMAIL: 'alarms' })).toThrow(
      'ALARM_EMAIL must be an email address.',
    );
  });

  it('requires at least one allowlisted address when it synthesizes an environment', () => {
    expect(() => loadConfig({ ...exampleVariables, SIGNUP_ALLOWLIST: ' , ' })).toThrow(
      'SIGNUP_ALLOWLIST must list at least one address to synthesize an environment.',
    );
  });

  it('lowercases allowlisted addresses and drops duplicates', () => {
    const config = loadConfig({
      ...exampleVariables,
      SIGNUP_ALLOWLIST: 'Owner@Example.com,owner@example.com , friend@example.com',
    });

    expect(config.signUpAllowlist).toEqual(['owner@example.com', 'friend@example.com']);
  });

  it('rejects an allowlist entry that is not an email address without echoing it', () => {
    expect(() =>
      loadConfig({ ...exampleVariables, SIGNUP_ALLOWLIST: 'owner@example.com;friend@example.com' }),
    ).toThrow(/^SIGNUP_ALLOWLIST must be comma-separated email addresses; 1 entries are not\.$/);
  });

  it('rejects an account ID that is not 12 digits', () => {
    expect(() => loadConfig({ ...exampleVariables, PROD_ACCOUNT_ID: '7777-8888-9999' })).toThrow(
      'PROD_ACCOUNT_ID must be a 12-digit AWS account ID.',
    );
  });
});
