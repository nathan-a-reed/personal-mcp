import { Duration, RemovalPolicy, Stack, Validations, type StackProps } from 'aws-cdk-lib';
import {
  AttributeType,
  Billing,
  ProjectionType,
  TableEncryptionV2,
  TableV2,
} from 'aws-cdk-lib/aws-dynamodb';
import { ManagedPolicy, PolicyStatement } from 'aws-cdk-lib/aws-iam';
import { Key } from 'aws-cdk-lib/aws-kms';
import type { RetentionDays } from 'aws-cdk-lib/aws-logs';
import {
  BlockPublicAccess,
  Bucket,
  BucketEncryption,
  ObjectOwnership,
  type CfnBucket,
} from 'aws-cdk-lib/aws-s3';
import type { Construct } from 'constructs';

export interface DataStackProps extends StackProps {
  /** Keep the key, table, and bodies bucket if the stack is deleted. */
  readonly retainData: boolean;
  /** How long to keep the bodies bucket's access logs. */
  readonly logRetention: RetentionDays;
}

/** Old object versions are kept this long, so a purge is complete after it (ADR 0010). */
const noncurrentBodyRetention = Duration.days(30);

/** Index of live records by path, for folder listing and search (ADR 0010). */
export const memoryPathIndexName = 'ByPath';

/** The memory bank's key, table, and bucket for large record bodies. Stateful. */
export class DataStack extends Stack {
  public readonly memoryKey: Key;
  public readonly memoryTable: TableV2;
  public readonly bodiesBucket: Bucket;
  /** Read and write access to body objects, for the MCP function's role. */
  public readonly bodiesAccessPolicy: ManagedPolicy;

  constructor(scope: Construct, id: string, props: DataStackProps) {
    super(scope, id, props);
    // Records hold personal information that cannot be recreated, so prod keeps them
    // and the key that decrypts them if the stack is deleted.
    const removalPolicy = props.retainData ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY;

    // A customer-managed key, so only roles granted it in IAM can read records, and its
    // use is logged in CloudTrail (ADR 0010).
    this.memoryKey = new Key(this, 'MemoryKey', {
      description: 'Encrypts personal-mcp memory records',
      enableKeyRotation: true,
      removalPolicy,
    });

    this.memoryTable = new TableV2(this, 'MemoryTable', {
      partitionKey: { name: 'pk', type: AttributeType.STRING },
      sortKey: { name: 'sk', type: AttributeType.STRING },
      billing: Billing.onDemand(),
      encryption: TableEncryptionV2.customerManagedKey(this.memoryKey),
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      deletionProtection: props.retainData,
      removalPolicy,
      globalSecondaryIndexes: [
        {
          indexName: memoryPathIndexName,
          partitionKey: { name: 'pk', type: AttributeType.STRING },
          // Only live current records carry `activePath`, so versions and deleted records
          // stay out of the index, and listing a folder never reads record bodies.
          sortKey: { name: 'activePath', type: AttributeType.STRING },
          projectionType: ProjectionType.INCLUDE,
          nonKeyAttributes: ['subject', 'tags', 'lastEditedAt'],
        },
      ],
    });

    // Access log objects name the user ID and body hash only, never content. Log delivery
    // supports only S3-managed encryption, so this bucket cannot use the memory key.
    const accessLogsBucket = new Bucket(this, 'BodiesAccessLogs', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      lifecycleRules: [{ expiration: Duration.days(props.logRetention) }],
      removalPolicy,
    });
    Validations.of(accessLogsBucket).acknowledge({
      id: 'AwsSolutions::AwsSolutions-S1',
      reason: 'This bucket holds the bodies bucket access logs; logging it would log the logs.',
    });

    this.bodiesBucket = new Bucket(this, 'BodiesBucket', {
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      encryption: BucketEncryption.KMS,
      encryptionKey: this.memoryKey,
      // One data key per bucket instead of a KMS call for every object.
      bucketKeyEnabled: true,
      enforceSSL: true,
      versioned: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      serverAccessLogsBucket: accessLogsBucket,
      lifecycleRules: [{ noncurrentVersionExpiration: noncurrentBodyRetention }],
      // In test, deleting the stack fails until the bucket is emptied, which keeps a
      // stack deletion from removing bodies without someone deciding to.
      removalPolicy,
    });

    // Defined here rather than on the function, so the bucket ARN is a reference within this
    // stack and the wildcard finding below has a fixed ID. Bodies are written once under
    // their hash and never deleted by the function.
    this.bodiesAccessPolicy = new ManagedPolicy(this, 'BodiesAccessPolicy', {
      description: 'Read and write personal-mcp memory record bodies',
      statements: [
        new PolicyStatement({
          actions: ['s3:GetObject', 's3:PutObject'],
          resources: [this.bodiesBucket.arnForObjects('*')],
        }),
      ],
    });
    const bucketLogicalId = this.resolve(
      this.getLogicalId(this.bodiesBucket.node.defaultChild as CfnBucket),
    ) as string;
    Validations.of(this.bodiesAccessPolicy).acknowledge({
      id: `AwsSolutions::AwsSolutions-IAM5[Resource::<${bucketLogicalId}.Arn>/*]`,
      reason:
        'Body objects are keyed by user ID and content hash, so the function needs every object in the bucket; the code scopes keys to the caller (ADR 0010).',
    });
  }
}
