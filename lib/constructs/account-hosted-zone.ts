import { HostedZone, type IHostedZone } from 'aws-cdk-lib/aws-route53';
import { StringParameter } from 'aws-cdk-lib/aws-ssm';
import type { Construct } from 'constructs';
import type { HostedZoneParameters } from '../config.ts';

/**
 * The account's hosted zone, owned by aws-foundation and read from its SSM
 * parameters at deploy time. The zone name is a token, so records must be
 * named relative to the zone.
 */
export function accountHostedZone(
  scope: Construct,
  id: string,
  parameters: HostedZoneParameters,
): IHostedZone {
  return HostedZone.fromHostedZoneAttributes(scope, id, {
    hostedZoneId: StringParameter.valueForStringParameter(scope, parameters.zoneId),
    zoneName: StringParameter.valueForStringParameter(scope, parameters.zoneName),
  });
}
