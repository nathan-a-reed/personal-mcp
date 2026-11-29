import { App } from 'aws-cdk-lib';
import { loadConfig } from '../lib/config.ts';
import { addPersonalMcp } from '../lib/personal-mcp-app.ts';

const app = new App();
addPersonalMcp(app, loadConfig(process.env));
