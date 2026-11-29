import { fileURLToPath } from 'node:url';
import { CfnOutput, Duration, Stack, Validations, type StackProps } from 'aws-cdk-lib';
import { AccessLogFormat } from 'aws-cdk-lib/aws-apigateway';
import {
  ApiMapping,
  HttpApi,
  HttpMethod,
  HttpStage,
  LogGroupLogDestination,
  type IDomainName,
} from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import {
  Alarm,
  ComparisonOperator,
  Metric,
  TreatMissingData,
  type IMetric,
} from 'aws-cdk-lib/aws-cloudwatch';
import { SnsAction } from 'aws-cdk-lib/aws-cloudwatch-actions';
import { Operation, type ITableV2 } from 'aws-cdk-lib/aws-dynamodb';
import { Grant } from 'aws-cdk-lib/aws-iam';
import {
  Architecture,
  Function as LambdaFunction,
  Runtime,
  type IFunction,
} from 'aws-cdk-lib/aws-lambda';
import { LogGroup, type RetentionDays } from 'aws-cdk-lib/aws-logs';
import type { IManagedPolicy } from 'aws-cdk-lib/aws-iam';
import type { IBucket } from 'aws-cdk-lib/aws-s3';
import { Topic } from 'aws-cdk-lib/aws-sns';
import { EmailSubscription } from 'aws-cdk-lib/aws-sns-subscriptions';
import type { Construct } from 'constructs';
import { mcpPath, mcpUrl } from '../config.ts';
import { pythonFunctionCode } from '../constructs/python-function-code.ts';
import { memoryPathIndexName } from './data-stack.ts';

const functionsDir = fileURLToPath(new URL('../../functions', import.meta.url));

export interface ApiStackProps extends StackProps {
  /** The only address the API is served on. */
  readonly domainName: IDomainName;
  readonly userPoolId: string;
  readonly clientId: string;
  /** Scope a token must grant, for example `https://personal-mcp.nathanreed.dev/mcp/mcp`. */
  readonly requiredScope: string;
  readonly logRetention: RetentionDays;
  readonly throttle: { readonly rateLimit: number; readonly burstLimit: number };
  readonly alarmEmail: string;
  /** The user pool's Pre sign-up trigger, alarmed here with the API's functions. */
  readonly preSignUpFunction: IFunction;
  /** The memory bank's table, encrypted with a customer-managed key. */
  readonly memoryTable: ITableV2;
  /** Record bodies too large for the table, encrypted with the same key. */
  readonly bodiesBucket: IBucket;
  /** Lets the function read and write body objects (`DataStack.bodiesAccessPolicy`). */
  readonly bodiesAccessPolicy: IManagedPolicy;
}

/**
 * Everything the memory service does with the table. Transactions are authorized
 * by their item actions; there is no Scan, and records are never removed (ADR 0010).
 */
const memoryTableActions = [
  'dynamodb:GetItem',
  'dynamodb:BatchGetItem',
  'dynamodb:Query',
  'dynamodb:PutItem',
  'dynamodb:UpdateItem',
  'dynamodb:ConditionCheckItem',
];

/**
 * The key actions CDK grants for reading and writing a table, spelled out instead of
 * `kms:ReEncrypt*` and `kms:GenerateDataKey*`, without the asymmetric key pair actions.
 */
const memoryKeyActions = [
  'kms:Decrypt',
  'kms:DescribeKey',
  'kms:Encrypt',
  'kms:ReEncryptFrom',
  'kms:ReEncryptTo',
  'kms:GenerateDataKey',
  'kms:GenerateDataKeyWithoutPlaintext',
];

/** The MCP server: an HTTP API in front of the MCP function. Stateless. */
export class ApiStack extends Stack {
  public readonly api: HttpApi;
  public readonly mcpFunction: LambdaFunction;
  public readonly alarmTopic: Topic;

  constructor(scope: Construct, id: string, props: ApiStackProps) {
    super(scope, id, props);

    this.mcpFunction = new LambdaFunction(this, 'McpFunction', {
      runtime: Runtime.PYTHON_3_15,
      architecture: Architecture.ARM_64,
      handler: 'mcp_server.handler.lambda_handler',
      code: pythonFunctionCode(functionsDir, Runtime.PYTHON_3_15),
      // Starting point; size by measured duration and memory once it serves real traffic.
      memorySize: 512,
      timeout: Duration.seconds(15),
      environment: {
        USER_POOL_ID: props.userPoolId,
        USER_POOL_CLIENT_ID: props.clientId,
        REQUIRED_SCOPE: props.requiredScope,
        MEMORY_TABLE_NAME: props.memoryTable.tableName,
        MEMORY_BUCKET_NAME: props.bodiesBucket.bucketName,
        POWERTOOLS_SERVICE_NAME: 'personal-mcp',
      },
      logGroup: new LogGroup(this, 'McpFunctionLogs', { retention: props.logRetention }),
    });
    const memoryKey = props.memoryTable.encryptionKey;
    if (!memoryKey) {
      throw new Error('The memory table must be encrypted with a customer-managed key.');
    }
    // Named resources instead of the `index/*` that `table.grant()` adds.
    Grant.addToPrincipal({
      grantee: this.mcpFunction,
      actions: memoryTableActions,
      resourceArns: [
        props.memoryTable.tableArn,
        `${props.memoryTable.tableArn}/index/${memoryPathIndexName}`,
      ],
    });
    memoryKey.grant(this.mcpFunction, ...memoryKeyActions);
    this.mcpFunction.role?.addManagedPolicy(props.bodiesAccessPolicy);
    Validations.of(this.mcpFunction).acknowledge({
      id: 'AwsSolutions::AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]',
      reason:
        'AWSLambdaBasicExecutionRole only lets the function write its own logs; table and key access is granted on those resources alone.',
    });

    this.api = new HttpApi(this, 'McpApi', {
      description: 'personal-mcp MCP server',
      createDefaultStage: false,
      // The custom domain is the only resource URL, so clients and the protected
      // resource metadata always agree on it.
      disableExecuteApiEndpoint: true,
    });
    const integration = new HttpLambdaIntegration('McpIntegration', this.mcpFunction);
    // Only MCP and its metadata reach the function; any other path is answered by API Gateway.
    const routes = [
      ...this.api.addRoutes({ path: mcpPath, methods: [HttpMethod.ANY], integration }),
      ...this.api.addRoutes({
        path: `/.well-known/oauth-protected-resource${mcpPath}`,
        methods: [HttpMethod.GET],
        integration,
      }),
    ];
    for (const route of routes) {
      Validations.of(route).acknowledge({
        id: 'AwsSolutions::AwsSolutions-APIG4',
        reason:
          'The function validates Cognito access tokens itself, so a 401 can carry the resource_metadata challenge MCP clients need (ADR 0005).',
      });
    }

    const accessLogs = new LogGroup(this, 'McpApiAccessLogs', { retention: props.logRetention });
    const stage = new HttpStage(this, 'DefaultStage', {
      httpApi: this.api,
      stageName: '$default',
      autoDeploy: true,
      throttle: props.throttle,
      accessLogSettings: {
        destination: new LogGroupLogDestination(accessLogs),
        // No source IP or user agent: logs never hold personal data.
        format: AccessLogFormat.custom(
          JSON.stringify({
            requestId: '$context.requestId',
            requestTime: '$context.requestTimeEpoch',
            method: '$context.httpMethod',
            path: '$context.path',
            status: '$context.status',
            latency: '$context.responseLatency',
            integrationError: '$context.integrationErrorMessage',
          }),
        ),
      },
    });

    new ApiMapping(this, 'McpApiMapping', {
      api: this.api,
      domainName: props.domainName,
      stage,
    });

    this.alarmTopic = new Topic(this, 'AlarmTopic', { enforceSSL: true });
    this.alarmTopic.addSubscription(new EmailSubscription(props.alarmEmail));
    Validations.of(this.alarmTopic).acknowledge({
      id: 'AwsSolutions::AwsSolutions-SNS2',
      reason:
        'CloudWatch alarms cannot publish to a topic encrypted with the AWS managed key, and alarm notifications hold no sensitive data.',
    });
    const alarmAction = new SnsAction(this.alarmTopic);
    const alarm = (alarmId: string, metric: IMetric, description: string): void => {
      new Alarm(this, alarmId, {
        metric,
        threshold: 1,
        evaluationPeriods: 1,
        comparisonOperator: ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: TreatMissingData.NOT_BREACHING,
        alarmDescription: description,
      }).addAlarmAction(alarmAction);
    };
    const period = Duration.minutes(5);
    alarm(
      'McpFunctionErrors',
      this.mcpFunction.metricErrors({ period }),
      'The MCP function raised an error.',
    );
    alarm(
      'McpFunctionThrottles',
      this.mcpFunction.metricThrottles({ period }),
      'Lambda throttled the MCP function.',
    );
    // The trigger rejects a sign-up by failing, so this also reports turned-away sign-ups.
    alarm(
      'PreSignUpFunctionErrors',
      props.preSignUpFunction.metricErrors({ period }),
      'The Pre sign-up trigger rejected a sign-up or failed.',
    );
    alarm(
      'PreSignUpFunctionThrottles',
      props.preSignUpFunction.metricThrottles({ period }),
      'Lambda throttled the Pre sign-up trigger.',
    );
    // A tool that crashes still returns 200, so Lambda's Errors metric never counts it.
    // The function publishes this metric through Powertools (`mcp_server/tools.py`).
    alarm(
      'McpToolFailures',
      new Metric({
        namespace: 'PersonalMcp',
        metricName: 'ToolFailures',
        dimensionsMap: { service: 'personal-mcp' },
        statistic: 'Sum',
        period,
      }),
      'An MCP tool failed unexpectedly.',
    );
    // A body that fails its hash check, or is missing, means stored data changed outside
    // the server; the record is not returned.
    alarm(
      'MemoryBodyIntegrityFailures',
      new Metric({
        namespace: 'PersonalMcp',
        metricName: 'BodyIntegrityFailures',
        dimensionsMap: { service: 'personal-mcp' },
        statistic: 'Sum',
        period,
      }),
      'A memory record body failed its integrity check.',
    );
    alarm(
      'MemoryTableThrottles',
      props.memoryTable.metricThrottledRequestsForOperations({
        operations: [
          Operation.GET_ITEM,
          Operation.BATCH_GET_ITEM,
          Operation.QUERY,
          Operation.PUT_ITEM,
          Operation.UPDATE_ITEM,
          Operation.TRANSACT_WRITE_ITEMS,
        ],
        period,
      }),
      'DynamoDB throttled requests to the memory table.',
    );
    alarm(
      'McpApiServerErrors',
      this.api.metricServerError({ period }),
      'The MCP API returned a 5xx response.',
    );

    new CfnOutput(this, 'McpUrl', {
      description: 'URL to add as a Claude connector',
      value: mcpUrl(props.domainName.name),
    });
  }
}
