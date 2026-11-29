import { RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import {
  AttributeType,
  Billing,
  ProjectionType,
  TableEncryptionV2,
  TableV2,
} from 'aws-cdk-lib/aws-dynamodb';
import { Key } from 'aws-cdk-lib/aws-kms';
import type { Construct } from 'constructs';

export interface DataStackProps extends StackProps {
  /** Keep the key and table if the stack is deleted. */
  readonly retainData: boolean;
}

/** Index of live records by path, for folder listing and search (ADR 0010). */
export const memoryPathIndexName = 'ByPath';

/** The memory bank's key and table. Stateful. */
export class DataStack extends Stack {
  public readonly memoryKey: Key;
  public readonly memoryTable: TableV2;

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
  }
}
