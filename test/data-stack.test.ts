import { Match, Template } from 'aws-cdk-lib/assertions';
import { describe, expect, it } from 'vitest';
import { loadConfig, type EnvironmentName } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleAccounts, exampleVariables } from './fixtures.ts';

function dataTemplate(environment: EnvironmentName): Template {
  const stage = addPersonalMcp(createTestApp(), loadConfig(exampleVariables))[environment];
  if (!stage) {
    throw new Error(`No ${environment} stage`);
  }
  return Template.fromStack(stage.data);
}

const environments: EnvironmentName[] = ['test', 'prod'];

describe.each(environments)('memory data in %s', (environment) => {
  const template = dataTemplate(environment);

  it('rotates the key and leaves its use to IAM grants alone', () => {
    template.hasResourceProperties('AWS::KMS::Key', {
      EnableKeyRotation: true,
      KeyPolicy: {
        Statement: [
          {
            Action: 'kms:*',
            Effect: 'Allow',
            Principal: { AWS: `arn:aws:iam::${exampleAccounts[environment]}:root` },
            Resource: '*',
          },
        ],
      },
    });
  });

  it('encrypts the table with the memory key and keeps point-in-time recovery', () => {
    const [key] = Object.keys(template.findResources('AWS::KMS::Key'));
    template.hasResourceProperties('AWS::DynamoDB::GlobalTable', {
      BillingMode: 'PAY_PER_REQUEST',
      SSESpecification: { SSEEnabled: true, SSEType: 'KMS' },
      Replicas: [
        Match.objectLike({
          SSESpecification: { KMSMasterKeyId: { 'Fn::GetAtt': [key, 'Arn'] } },
          PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
        }),
      ],
    });
  });

  it('indexes live records by path without their bodies', () => {
    template.hasResourceProperties('AWS::DynamoDB::GlobalTable', {
      GlobalSecondaryIndexes: [
        {
          IndexName: 'ByPath',
          KeySchema: [
            { AttributeName: 'pk', KeyType: 'HASH' },
            { AttributeName: 'activePath', KeyType: 'RANGE' },
          ],
          Projection: {
            ProjectionType: 'INCLUDE',
            NonKeyAttributes: ['subject', 'tags', 'lastEditedAt'],
          },
        },
      ],
    });
  });
});

describe('memory data retention', () => {
  it('keeps the key and table in prod if the stack is deleted', () => {
    const template = dataTemplate('prod');

    template.hasResource('AWS::KMS::Key', { DeletionPolicy: 'Retain' });
    template.hasResource('AWS::DynamoDB::GlobalTable', {
      DeletionPolicy: 'Retain',
      Properties: { Replicas: [Match.objectLike({ DeletionProtectionEnabled: true })] },
    });
  });

  it('removes the key and table in test with the stack', () => {
    const template = dataTemplate('test');

    template.hasResource('AWS::KMS::Key', { DeletionPolicy: 'Delete' });
    template.hasResource('AWS::DynamoDB::GlobalTable', {
      DeletionPolicy: 'Delete',
      Properties: { Replicas: [Match.objectLike({ DeletionProtectionEnabled: false })] },
    });
  });
});

describe('memory data stack', () => {
  it('holds only the key and table', () => {
    const types = Object.values(dataTemplate('test').toJSON().Resources as object)
      .map((resource) => (resource as { Type: string }).Type)
      .filter((type) => type !== 'AWS::CDK::Metadata');

    expect(types.sort()).toEqual(['AWS::DynamoDB::GlobalTable', 'AWS::KMS::Key']);
  });
});
