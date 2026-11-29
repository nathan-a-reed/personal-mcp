import { Match, Template } from 'aws-cdk-lib/assertions';
import { describe, expect, it } from 'vitest';
import { loadConfig, type EnvironmentName } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleVariables } from './fixtures.ts';

function apiTemplate(environment: EnvironmentName): Template {
  const stage = addPersonalMcp(createTestApp(), loadConfig(exampleVariables))[environment];
  if (!stage) {
    throw new Error(`No ${environment} stage`);
  }
  return Template.fromStack(stage.api);
}

interface PolicyStatement {
  Action: string[];
  Resource: unknown;
}

/** Statements of the MCP function role's inline policy. */
function mcpFunctionStatements(template: Template): PolicyStatement[] {
  const policies = Object.values(template.findResources('AWS::IAM::Policy')) as {
    Properties: { PolicyDocument: { Statement: PolicyStatement[] } };
  }[];
  return policies.flatMap((policy) => policy.Properties.PolicyDocument.Statement);
}

describe('MCP API', () => {
  const template = apiTemplate('test');

  it('runs the MCP handler on Python 3.15 on arm64', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Runtime: 'python3.15',
      Architectures: ['arm64'],
      Handler: 'mcp_server.handler.lambda_handler',
    });
  });

  it('tells the function which user pool, client, and scope to accept', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Environment: {
        Variables: Match.objectLike({
          USER_POOL_ID: Match.anyValue(),
          USER_POOL_CLIENT_ID: Match.anyValue(),
          REQUIRED_SCOPE: Match.anyValue(),
        }),
      },
    });
  });

  it('tells the function which memory table to use', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'mcp_server.handler.lambda_handler',
      Environment: { Variables: Match.objectLike({ MEMORY_TABLE_NAME: Match.anyValue() }) },
    });
  });

  it('tells the function where large record bodies are kept and lets it reach them', () => {
    template.hasResourceProperties('AWS::Lambda::Function', {
      Handler: 'mcp_server.handler.lambda_handler',
      Environment: { Variables: Match.objectLike({ MEMORY_BUCKET_NAME: Match.anyValue() }) },
    });
    template.hasResourceProperties('AWS::IAM::Role', {
      ManagedPolicyArns: Match.arrayWith([
        { 'Fn::GetStackOutput': Match.objectLike({ StackName: 'PersonalMcp-Test-Data' }) },
      ]),
    });
  });

  it('lets the function read and write memory records but never scan or delete them', () => {
    const statements = mcpFunctionStatements(template);
    const tableStatement = statements.find((statement) =>
      statement.Action.some((action) => action.startsWith('dynamodb:')),
    );

    expect(tableStatement?.Action.sort()).toEqual([
      'dynamodb:BatchGetItem',
      'dynamodb:ConditionCheckItem',
      'dynamodb:GetItem',
      'dynamodb:PutItem',
      'dynamodb:Query',
      'dynamodb:UpdateItem',
    ]);
    expect(JSON.stringify(tableStatement?.Resource)).toContain('/index/ByPath');
    expect(JSON.stringify(tableStatement?.Resource)).not.toContain('*');
  });

  it('lets the function use the memory key for nothing but encrypting and decrypting', () => {
    const statements = mcpFunctionStatements(template);
    const keyStatement = statements.find((statement) =>
      statement.Action.some((action) => action.startsWith('kms:')),
    );

    expect(keyStatement?.Action.sort()).toEqual([
      'kms:Decrypt',
      'kms:DescribeKey',
      'kms:Encrypt',
      'kms:GenerateDataKey',
      'kms:GenerateDataKeyWithoutPlaintext',
      'kms:ReEncryptFrom',
      'kms:ReEncryptTo',
    ]);
    expect(JSON.stringify(keyStatement?.Resource)).toContain('MemoryKey');
    expect(statements).toHaveLength(2);
  });

  it('routes only MCP and its protected resource metadata to the function', () => {
    const routeKeys = Object.values(template.findResources('AWS::ApiGatewayV2::Route')).map(
      (route) => (route as { Properties: { RouteKey: string } }).Properties.RouteKey,
    );

    expect(routeKeys.sort()).toEqual(['ANY /mcp', 'GET /.well-known/oauth-protected-resource/mcp']);
  });

  it('is reachable only through the custom domain', () => {
    template.hasResourceProperties('AWS::ApiGatewayV2::Api', { DisableExecuteApiEndpoint: true });
    template.hasResourceProperties('AWS::ApiGatewayV2::ApiMapping', {
      DomainName: Match.anyValue(),
      Stage: '$default',
    });
    template.hasOutput('McpUrl', {
      Value: { 'Fn::Join': ['', ['https://', Match.anyValue(), '/mcp']] },
    });
  });

  it('throttles requests and writes access logs without personal data', () => {
    const stages = Object.values(template.findResources('AWS::ApiGatewayV2::Stage')) as {
      Properties: {
        DefaultRouteSettings: { ThrottlingRateLimit: number; ThrottlingBurstLimit: number };
        AccessLogSettings: { DestinationArn: unknown; Format: string };
      };
    }[];

    expect(stages).toHaveLength(1);
    const [stage] = stages;
    expect(stage?.Properties.DefaultRouteSettings).toMatchObject({
      ThrottlingRateLimit: 10,
      ThrottlingBurstLimit: 20,
    });
    expect(stage?.Properties.AccessLogSettings.DestinationArn).toBeDefined();
    expect(stage?.Properties.AccessLogSettings.Format).not.toMatch(/sourceIp|userAgent/);
  });

  it('emails alarms for function errors, function throttles, and API server errors', () => {
    const [topic] = Object.keys(template.findResources('AWS::SNS::Topic'));
    template.hasResourceProperties('AWS::SNS::Subscription', {
      Protocol: 'email',
      Endpoint: exampleVariables.ALARM_EMAIL,
    });
    for (const metricName of ['Errors', 'Throttles', '5xx']) {
      template.hasResourceProperties('AWS::CloudWatch::Alarm', {
        MetricName: metricName,
        AlarmActions: [{ Ref: topic }],
      });
    }
  });

  it('emails an alarm when a tool fails unexpectedly, which Lambda does not count as an error', () => {
    const [topic] = Object.keys(template.findResources('AWS::SNS::Topic'));
    template.hasResourceProperties('AWS::CloudWatch::Alarm', {
      Namespace: 'PersonalMcp',
      MetricName: 'ToolFailures',
      Dimensions: [{ Name: 'service', Value: 'personal-mcp' }],
      AlarmActions: [{ Ref: topic }],
    });
  });

  it('emails an alarm when a stored body fails its integrity check', () => {
    const [topic] = Object.keys(template.findResources('AWS::SNS::Topic'));
    template.hasResourceProperties('AWS::CloudWatch::Alarm', {
      Namespace: 'PersonalMcp',
      MetricName: 'BodyIntegrityFailures',
      AlarmActions: [{ Ref: topic }],
    });
  });

  it('emails an alarm when DynamoDB throttles the memory table', () => {
    const [topic] = Object.keys(template.findResources('AWS::SNS::Topic'));
    template.hasResourceProperties('AWS::CloudWatch::Alarm', {
      AlarmDescription: Match.stringLikeRegexp('memory table'),
      AlarmActions: [{ Ref: topic }],
    });
  });

  it('emails an alarm when the Pre sign-up trigger rejects a sign-up or fails', () => {
    const [topic] = Object.keys(template.findResources('AWS::SNS::Topic'));
    template.hasResourceProperties('AWS::CloudWatch::Alarm', {
      MetricName: 'Errors',
      AlarmDescription: Match.stringLikeRegexp('Pre sign-up'),
      AlarmActions: [{ Ref: topic }],
    });
  });

  it('accepts alarm notifications only over TLS', () => {
    template.hasResourceProperties('AWS::SNS::TopicPolicy', {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Effect: 'Deny',
            Condition: { Bool: { 'aws:SecureTransport': 'false' } },
          }),
        ]),
      },
    });
  });
});

describe('log retention', () => {
  it.each([
    ['test', 30],
    ['prod', 90],
  ] as const)('keeps %s logs for %i days', (environment, days) => {
    const logGroups = Object.values(
      apiTemplate(environment).findResources('AWS::Logs::LogGroup'),
    ) as { Properties: { RetentionInDays: number } }[];

    expect(logGroups.map((group) => group.Properties.RetentionInDays)).toEqual([days, days]);
  });
});
