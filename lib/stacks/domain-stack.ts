import { Stack, type StackProps } from 'aws-cdk-lib';
import { DomainName, EndpointType, SecurityPolicy } from 'aws-cdk-lib/aws-apigatewayv2';
import { Certificate, CertificateValidation } from 'aws-cdk-lib/aws-certificatemanager';
import { ARecord, RecordTarget } from 'aws-cdk-lib/aws-route53';
import { ApiGatewayv2DomainProperties } from 'aws-cdk-lib/aws-route53-targets';
import type { Construct } from 'constructs';
import type { DomainConfig } from '../config.ts';
import { accountHostedZone } from '../constructs/account-hosted-zone.ts';

export interface DomainStackProps extends StackProps {
  readonly domain: DomainConfig;
}

/**
 * The API's domain name and record, and the certificate the API and sign-in
 * domains share. Deployed before the other stacks, because Cognito accepts a
 * custom sign-in domain only once its parent domain resolves (ADR 0007).
 */
export class DomainStack extends Stack {
  public readonly apiDomainName: DomainName;
  /** Covers the API and sign-in domains; Cognito requires it in us-east-1, where the app runs. */
  public readonly certificate: Certificate;

  constructor(scope: Construct, id: string, props: DomainStackProps) {
    super(scope, id, props);
    const { apiLabel, signInLabel, zoneParameters } = props.domain;

    const zone = accountHostedZone(this, 'Zone', zoneParameters);
    const apiHostName = `${apiLabel}.${zone.zoneName}`;
    const signInHostName = `${signInLabel}.${apiHostName}`;

    this.certificate = new Certificate(this, 'Certificate', {
      domainName: apiHostName,
      subjectAlternativeNames: [signInHostName],
      validation: CertificateValidation.fromDns(zone),
    });

    this.apiDomainName = new DomainName(this, 'ApiDomainName', {
      domainName: apiHostName,
      certificate: this.certificate,
      endpointType: EndpointType.REGIONAL,
      securityPolicy: SecurityPolicy.TLS_1_2,
    });

    new ARecord(this, 'ApiRecord', {
      zone,
      recordName: apiLabel,
      target: RecordTarget.fromAlias(
        new ApiGatewayv2DomainProperties(
          this.apiDomainName.regionalDomainName,
          this.apiDomainName.regionalHostedZoneId,
        ),
      ),
    });
  }
}
