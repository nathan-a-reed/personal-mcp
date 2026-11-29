import { fileURLToPath } from 'node:url';
import {
  CfnOutput,
  Duration,
  RemovalPolicy,
  Stack,
  Validations,
  type StackProps,
} from 'aws-cdk-lib';
import {
  AccountRecovery,
  CfnManagedLoginBranding,
  FeaturePlan,
  ManagedLoginVersion,
  Mfa,
  OAuthScope,
  ResourceServerScope,
  StandardThreatProtectionMode,
  UserPool,
  UserPoolClient,
  UserPoolClientIdentityProvider,
  UserPoolEmail,
  type CfnUserPool,
} from 'aws-cdk-lib/aws-cognito';
import type { ICertificate } from 'aws-cdk-lib/aws-certificatemanager';
import { Architecture, Function as LambdaFunction, Runtime } from 'aws-cdk-lib/aws-lambda';
import { LogGroup } from 'aws-cdk-lib/aws-logs';
import { ARecord, RecordTarget } from 'aws-cdk-lib/aws-route53';
import { UserPoolDomainTarget } from 'aws-cdk-lib/aws-route53-targets';
import { StringParameter } from 'aws-cdk-lib/aws-ssm';
import type { Construct } from 'constructs';
import {
  mcpUrl,
  type DomainConfig,
  type EnvironmentConfig,
  type McpScopeConfig,
  type UserPoolEmailConfig,
} from '../config.ts';
import { accountHostedZone } from '../constructs/account-hosted-zone.ts';
import { pythonFunctionCode } from '../constructs/python-function-code.ts';

const functionsDir = fileURLToPath(new URL('../../functions', import.meta.url));

export interface AuthStackProps extends StackProps {
  readonly environmentConfig: EnvironmentConfig;
  readonly domain: DomainConfig;
  /** Must cover the sign-in domain. */
  readonly certificate: ICertificate;
  readonly claudeCallbackUrls: readonly string[];
  readonly mcpScope: McpScopeConfig;
  /** Addresses that may sign up; anyone else is turned away by the Pre sign-up trigger. */
  readonly signUpAllowlist: readonly string[];
}

/** The user pool and the app client Claude signs in with. Stateful. */
export class AuthStack extends Stack {
  public readonly userPool: UserPool;
  public readonly claudeClient: UserPoolClient;
  public readonly preSignUpFunction: LambdaFunction;
  /** Scope a token must grant to call the MCP server. */
  public readonly mcpScope: string;

  constructor(scope: Construct, id: string, props: AuthStackProps) {
    super(scope, id, props);
    const { retainData, userPoolEmail, logRetention } = props.environmentConfig;

    // In SSM rather than the function's environment, so an address can be removed at once with
    // put-parameter; the next deploy sets it back to SIGNUP_ALLOWLIST (ADR 0008).
    const allowlist = new StringParameter(this, 'SignUpAllowlist', {
      description: 'Email addresses that may sign up to personal-mcp, comma-separated',
      stringValue: props.signUpAllowlist.join(','),
    });
    this.preSignUpFunction = new LambdaFunction(this, 'PreSignUpFunction', {
      runtime: Runtime.PYTHON_3_15,
      architecture: Architecture.ARM_64,
      handler: 'pre_sign_up.handler.lambda_handler',
      code: pythonFunctionCode(functionsDir, Runtime.PYTHON_3_15),
      memorySize: 256,
      // Cognito waits five seconds for a trigger.
      timeout: Duration.seconds(5),
      environment: {
        ALLOWLIST_PARAMETER: allowlist.parameterName,
        POWERTOOLS_SERVICE_NAME: 'personal-mcp',
      },
      logGroup: new LogGroup(this, 'PreSignUpFunctionLogs', { retention: logRetention }),
    });
    allowlist.grantRead(this.preSignUpFunction);
    Validations.of(this.preSignUpFunction).acknowledge({
      id: 'AwsSolutions::AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]',
      reason:
        'AWSLambdaBasicExecutionRole only lets the function write its own logs; reading the allowlist is granted on that parameter alone.',
    });

    this.userPool = new UserPool(this, 'UserPool', {
      // Anyone may start a sign-up; the Pre sign-up trigger rejects addresses not on the allowlist.
      selfSignUpEnabled: true,
      lambdaTriggers: { preSignUp: this.preSignUpFunction },
      signInAliases: { email: true },
      signInCaseSensitive: false,
      autoVerify: { email: true },
      keepOriginal: { email: true },
      standardAttributes: { email: { required: true, mutable: true } },
      mfa: Mfa.REQUIRED,
      mfaSecondFactor: { otp: true, sms: false },
      passwordPolicy: {
        minLength: 12,
        requireLowercase: true,
        requireUppercase: true,
        requireDigits: true,
        requireSymbols: true,
        tempPasswordValidity: Duration.days(3),
      },
      accountRecovery: AccountRecovery.EMAIL_ONLY,
      featurePlan: FeaturePlan.PLUS,
      standardThreatProtectionMode: StandardThreatProtectionMode.FULL_FUNCTION,
      email: this.email(userPoolEmail),
      deletionProtection: retainData,
      removalPolicy: retainData ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    });

    if (userPoolEmail.sender === 'ses') {
      // The identity belongs to aws-foundation, so its ARN comes from the SSM contract
      // rather than being built from the domain name.
      const cfnUserPool = this.userPool.node.defaultChild as CfnUserPool;
      cfnUserPool.addPropertyOverride(
        'EmailConfiguration.SourceArn',
        StringParameter.valueForStringParameter(this, userPoolEmail.identityArnParameter),
      );
    }

    const { apiLabel, signInLabel, zoneParameters } = props.domain;
    const zone = accountHostedZone(this, 'Zone', zoneParameters);
    const signInRecordName = `${signInLabel}.${apiLabel}`;
    // Cognito creates this domain only if its parent, the API domain, already resolves (ADR 0007).
    const domain = this.userPool.addDomain('SignInDomain', {
      customDomain: {
        domainName: `${signInRecordName}.${zone.zoneName}`,
        certificate: props.certificate,
      },
      managedLoginVersion: ManagedLoginVersion.NEWER_MANAGED_LOGIN,
    });
    new ARecord(this, 'SignInRecord', {
      zone,
      recordName: signInRecordName,
      target: RecordTarget.fromAlias(new UserPoolDomainTarget(domain)),
    });

    // A scope on a resource server marks tokens meant for the MCP server (ADR 0005). Claude
    // sends the MCP URL as the OAuth `resource`, and Cognito then grants only scopes of the
    // resource server with that identifier (ADR 0009).
    const resourceIdentifier = mcpUrl(`${apiLabel}.${zone.zoneName}`);
    const mcpServerScope = new ResourceServerScope({
      scopeName: props.mcpScope.scopeName,
      scopeDescription: 'Use the personal-mcp MCP server',
    });
    const resourceServer = this.userPool.addResourceServer('McpResourceServer', {
      identifier: resourceIdentifier,
      // The name defaults to the identifier, but a name may not contain a URL's `:` or `/`.
      userPoolResourceServerName: 'personal-mcp',
      scopes: [mcpServerScope],
    });
    this.mcpScope = `${resourceIdentifier}/${props.mcpScope.scopeName}`;

    // Claude connects as a pre-registered public client with PKCE: it is configured
    // with the client ID only (ADR 0006).
    this.claudeClient = this.userPool.addClient('ClaudeClient', {
      generateSecret: false,
      authFlows: { userSrp: true },
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [
          OAuthScope.OPENID,
          OAuthScope.EMAIL,
          OAuthScope.resourceServer(resourceServer, mcpServerScope),
        ],
        callbackUrls: [...props.claudeCallbackUrls],
      },
      supportedIdentityProviders: [UserPoolClientIdentityProvider.COGNITO],
      preventUserExistenceErrors: true,
      accessTokenValidity: Duration.hours(1),
      idTokenValidity: Duration.hours(1),
      refreshTokenValidity: Duration.days(30),
      // Claude asks public clients to rotate refresh tokens; the grace period covers retries.
      refreshTokenRotationGracePeriod: Duration.seconds(10),
    });

    // Managed login needs a style for the client; this uses Cognito's default look.
    new CfnManagedLoginBranding(this, 'ClaudeSignInBranding', {
      userPoolId: this.userPool.userPoolId,
      clientId: this.claudeClient.userPoolClientId,
      useCognitoProvidedValues: true,
    });

    new CfnOutput(this, 'UserPoolId', { value: this.userPool.userPoolId });
    new CfnOutput(this, 'ClaudeClientId', { value: this.claudeClient.userPoolClientId });
    new CfnOutput(this, 'SignInBaseUrl', { value: domain.baseUrl() });
  }

  private email(config: UserPoolEmailConfig): UserPoolEmail {
    if (config.sender === 'cognito') {
      return UserPoolEmail.withCognito();
    }
    const domain = config.fromAddress.split('@')[1];
    if (!domain) {
      throw new Error(`Invalid sender address: ${config.fromAddress}`);
    }
    return UserPoolEmail.withSES({
      fromEmail: config.fromAddress,
      fromName: 'personal-mcp',
      sesRegion: this.region,
      sesVerifiedDomain: domain,
    });
  }
}
