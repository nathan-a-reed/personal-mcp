import { CfnOutput, Duration, RemovalPolicy, Stack, type StackProps } from 'aws-cdk-lib';
import {
  AccountRecovery,
  CfnManagedLoginBranding,
  FeaturePlan,
  ManagedLoginVersion,
  Mfa,
  OAuthScope,
  StandardThreatProtectionMode,
  UserPool,
  UserPoolClient,
  UserPoolClientIdentityProvider,
  UserPoolEmail,
  type CfnUserPool,
} from 'aws-cdk-lib/aws-cognito';
import { StringParameter } from 'aws-cdk-lib/aws-ssm';
import type { Construct } from 'constructs';
import type { EnvironmentConfig, UserPoolEmailConfig } from '../config.ts';

export interface AuthStackProps extends StackProps {
  readonly environmentConfig: EnvironmentConfig;
  readonly claudeCodeCallbackPort: number;
}

/** The user pool and the app client Claude Code signs in with. Stateful. */
export class AuthStack extends Stack {
  public readonly userPool: UserPool;
  public readonly claudeCodeClient: UserPoolClient;

  constructor(scope: Construct, id: string, props: AuthStackProps) {
    super(scope, id, props);
    const { retainData, userPoolEmail, authDomainPrefix } = props.environmentConfig;

    this.userPool = new UserPool(this, 'UserPool', {
      // Accounts are created by an administrator until sign-up is limited to an allowlist.
      selfSignUpEnabled: false,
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

    const domain = this.userPool.addDomain('SignInDomain', {
      cognitoDomain: { domainPrefix: authDomainPrefix },
      managedLoginVersion: ManagedLoginVersion.NEWER_MANAGED_LOGIN,
    });

    // Claude Code runs on the user's machine and cannot keep a secret, so it is a
    // public client that relies on PKCE.
    this.claudeCodeClient = this.userPool.addClient('ClaudeCodeClient', {
      generateSecret: false,
      authFlows: { userSrp: true },
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.EMAIL],
        callbackUrls: [`http://localhost:${String(props.claudeCodeCallbackPort)}/callback`],
      },
      supportedIdentityProviders: [UserPoolClientIdentityProvider.COGNITO],
      preventUserExistenceErrors: true,
      accessTokenValidity: Duration.hours(1),
      idTokenValidity: Duration.hours(1),
      refreshTokenValidity: Duration.days(30),
    });

    // Managed login needs a style for the client; this uses Cognito's default look.
    new CfnManagedLoginBranding(this, 'ClaudeCodeSignInBranding', {
      userPoolId: this.userPool.userPoolId,
      clientId: this.claudeCodeClient.userPoolClientId,
      useCognitoProvidedValues: true,
    });

    new CfnOutput(this, 'UserPoolId', { value: this.userPool.userPoolId });
    new CfnOutput(this, 'ClaudeCodeClientId', { value: this.claudeCodeClient.userPoolClientId });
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
