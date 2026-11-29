import { Match, Template } from 'aws-cdk-lib/assertions';
import { describe, expect, it } from 'vitest';
import { loadConfig, type EnvironmentName } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleVariables } from './fixtures.ts';

function authTemplate(environment: EnvironmentName): Template {
  const stage = addPersonalMcp(createTestApp(), loadConfig(exampleVariables))[environment];
  if (!stage) {
    throw new Error(`No ${environment} stage`);
  }
  return Template.fromStack(stage.auth);
}

const environments: EnvironmentName[] = ['test', 'prod'];

describe.each(environments)('user pool in %s', (environment) => {
  const template = authTemplate(environment);

  it('lets people sign up only through the allowlist trigger', () => {
    const [trigger] = Object.keys(
      template.findResources('AWS::Lambda::Function', {
        Properties: { Handler: 'pre_sign_up.handler.lambda_handler' },
      }),
    );
    expect(trigger).toBeDefined();
    template.hasResourceProperties('AWS::Cognito::UserPool', {
      AdminCreateUserConfig: { AllowAdminCreateUserOnly: false },
      LambdaConfig: { PreSignUp: { 'Fn::GetAtt': [trigger, 'Arn'] } },
    });
  });

  it('keeps the allowlist in an SSM parameter that only the trigger can read', () => {
    template.hasResourceProperties('AWS::SSM::Parameter', {
      Type: 'String',
      Value: 'owner@example.com,friend@example.com',
    });
    const [parameter] = Object.keys(template.findResources('AWS::SSM::Parameter'));
    template.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'pre_sign_up.handler.lambda_handler',
      Architectures: ['arm64'],
      Environment: { Variables: Match.objectLike({ ALLOWLIST_PARAMETER: { Ref: parameter } }) },
    });
    const statements = Object.values(template.findResources('AWS::IAM::Policy')).flatMap(
      (policy) =>
        (policy as { Properties: { PolicyDocument: { Statement: { Resource: unknown }[] } } })
          .Properties.PolicyDocument.Statement,
    );
    expect(statements).toHaveLength(1);
    expect(JSON.stringify(statements[0]?.Resource)).toContain(parameter);
  });

  it('never puts allowlisted addresses in the trigger function', () => {
    const functions = template.findResources('AWS::Lambda::Function');

    expect(JSON.stringify(functions)).not.toContain('example.com');
  });

  it('keeps the trigger logs for a set period', () => {
    template.hasResourceProperties('AWS::Logs::LogGroup', {
      RetentionInDays: environment === 'prod' ? 90 : 30,
    });
  });

  it('requires a verified email address and an authenticator app', () => {
    template.hasResourceProperties('AWS::Cognito::UserPool', {
      AutoVerifiedAttributes: ['email'],
      MfaConfiguration: 'ON',
      EnabledMfas: ['SOFTWARE_TOKEN_MFA'],
    });
  });

  it('blocks sign-ins that threat protection rates as risky', () => {
    template.hasResourceProperties('AWS::Cognito::UserPool', {
      UserPoolTier: 'PLUS',
      UserPoolAddOns: { AdvancedSecurityMode: 'ENFORCED' },
    });
  });

  it('gives Claude a public client that signs in only through the authorization code flow', () => {
    template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      GenerateSecret: false,
      AllowedOAuthFlows: ['code'],
      AllowedOAuthFlowsUserPoolClient: true,
      CallbackURLs: [
        'https://claude.ai/api/mcp/auth_callback',
        'https://claude.com/api/mcp/auth_callback',
      ],
      SupportedIdentityProviders: ['COGNITO'],
    });
  });

  it('names the MCP scope after the MCP URL, which Claude sends as the OAuth resource', () => {
    const [zoneName] = Object.keys(
      template.findParameters('*', { Default: '/foundation/dns/zone-name' }),
    );
    template.hasResourceProperties('AWS::Cognito::UserPoolResourceServer', {
      Identifier: { 'Fn::Join': ['', ['https://personal-mcp.', { Ref: zoneName }, '/mcp']] },
      Scopes: [{ ScopeName: 'mcp', ScopeDescription: Match.anyValue() }],
    });
  });

  it('gives the resource server a name Cognito accepts', () => {
    const [server] = Object.values(
      template.findResources('AWS::Cognito::UserPoolResourceServer'),
    ) as { Properties: { Name: unknown } }[];

    // Cognito's pattern for resource server names.
    expect(server?.Properties.Name).toMatch(/^[\w\s+=,.@-]+$/);
  });

  it('lets the Claude client request the MCP scope', () => {
    const [resourceServer] = Object.keys(
      template.findResources('AWS::Cognito::UserPoolResourceServer'),
    );
    template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      AllowedOAuthScopes: Match.arrayWith([
        { 'Fn::Join': ['', [{ Ref: resourceServer }, '/mcp']] },
      ]),
    });
  });

  it('serves the sign-in pages on the custom domain under the API domain', () => {
    const [zoneName] = Object.keys(
      template.findParameters('*', { Default: '/foundation/dns/zone-name' }),
    );
    const signInHost = { 'Fn::Join': ['', ['auth.personal-mcp.', { Ref: zoneName }]] };

    template.resourceCountIs('AWS::Cognito::UserPoolDomain', 1);
    template.hasResourceProperties('AWS::Cognito::UserPoolDomain', {
      Domain: signInHost,
      CustomDomainConfig: { CertificateArn: Match.anyValue() },
    });
    const [domain] = Object.keys(template.findResources('AWS::Cognito::UserPoolDomain'));
    template.hasResourceProperties('AWS::Route53::RecordSet', {
      Name: { 'Fn::Join': ['', ['auth.personal-mcp.', { Ref: zoneName }, '.']] },
      Type: 'A',
      AliasTarget: Match.objectLike({
        DNSName: { 'Fn::GetAtt': [domain, 'CloudFrontDistribution'] },
      }),
    });
  });

  it('rotates refresh tokens', () => {
    template.hasResourceProperties('AWS::Cognito::UserPoolClient', {
      RefreshTokenRotation: Match.objectLike({ Feature: 'ENABLED' }),
    });
  });
});

describe('user pool retention', () => {
  it('keeps the prod user pool and protects it from deletion', () => {
    authTemplate('prod').hasResource('AWS::Cognito::UserPool', {
      DeletionPolicy: 'Retain',
      Properties: Match.objectLike({ DeletionProtection: 'ACTIVE' }),
    });
  });

  it('deletes the test user pool with its stack', () => {
    authTemplate('test').hasResource('AWS::Cognito::UserPool', {
      DeletionPolicy: 'Delete',
      Properties: Match.objectLike({ DeletionProtection: 'INACTIVE' }),
    });
  });
});

describe('user pool email', () => {
  it('sends prod email through the SES identity published by aws-foundation', () => {
    const template = authTemplate('prod');

    template.hasParameter('*', {
      Type: 'AWS::SSM::Parameter::Value<String>',
      Default: '/foundation/ses/identity-arn',
    });
    const [parameterName] = Object.keys(
      template.findParameters('*', { Default: '/foundation/ses/identity-arn' }),
    );
    expect(parameterName).toBeDefined();
    template.hasResourceProperties('AWS::Cognito::UserPool', {
      EmailConfiguration: {
        EmailSendingAccount: 'DEVELOPER',
        From: 'personal-mcp <noreply@nathanreed.dev>',
        SourceArn: { Ref: parameterName },
      },
    });
  });

  it('uses the Cognito sender in test', () => {
    authTemplate('test').hasResourceProperties('AWS::Cognito::UserPool', {
      EmailConfiguration: { EmailSendingAccount: 'COGNITO_DEFAULT' },
    });
  });
});
