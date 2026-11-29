import { Template } from 'aws-cdk-lib/assertions';
import { describe, expect, it } from 'vitest';
import { loadConfig } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';
import { createTestApp, exampleVariables } from './fixtures.ts';

function domainTemplate(): Template {
  const stage = addPersonalMcp(createTestApp(), loadConfig(exampleVariables)).test;
  if (!stage) {
    throw new Error('No test stage');
  }
  return Template.fromStack(stage.domain);
}

/** Logical ID of the stack parameter that reads the given SSM parameter. */
function ssmParameter(template: Template, name: string): string {
  const [parameter] = Object.keys(template.findParameters('*', { Default: name }));
  if (!parameter) {
    throw new Error(`No parameter reads ${name}`);
  }
  return parameter;
}

/** `<label>.<zone name>`, as CloudFormation builds it from the zone name parameter. */
function hostName(zoneName: string, label: string): unknown {
  return { 'Fn::Join': ['', [`${label}.`, { Ref: zoneName }]] };
}

describe('domain stack', () => {
  const template = domainTemplate();
  const zoneId = ssmParameter(template, '/foundation/dns/zone-id');
  const zoneName = ssmParameter(template, '/foundation/dns/zone-name');

  it('issues one DNS-validated certificate for the API and sign-in domains in the foundation zone', () => {
    template.resourceCountIs('AWS::CertificateManager::Certificate', 1);
    template.hasResourceProperties('AWS::CertificateManager::Certificate', {
      DomainName: hostName(zoneName, 'personal-mcp'),
      SubjectAlternativeNames: [hostName(zoneName, 'auth.personal-mcp')],
      ValidationMethod: 'DNS',
      DomainValidationOptions: [
        { DomainName: hostName(zoneName, 'personal-mcp'), HostedZoneId: { Ref: zoneId } },
        { DomainName: hostName(zoneName, 'auth.personal-mcp'), HostedZoneId: { Ref: zoneId } },
      ],
    });
  });

  it('serves the API domain over TLS 1.2 or later', () => {
    template.hasResourceProperties('AWS::ApiGatewayV2::DomainName', {
      DomainName: hostName(zoneName, 'personal-mcp'),
      DomainNameConfigurations: [{ EndpointType: 'REGIONAL', SecurityPolicy: 'TLS_1_2' }],
    });
  });

  it('points the API domain at API Gateway in the foundation zone', () => {
    const [domainName] = Object.keys(template.findResources('AWS::ApiGatewayV2::DomainName'));
    expect(domainName).toBeDefined();
    template.hasResourceProperties('AWS::Route53::RecordSet', {
      HostedZoneId: { Ref: zoneId },
      Name: { 'Fn::Join': ['', ['personal-mcp.', { Ref: zoneName }, '.']] },
      Type: 'A',
      AliasTarget: { DNSName: { 'Fn::GetAtt': [domainName, 'RegionalDomainName'] } },
    });
  });
});
