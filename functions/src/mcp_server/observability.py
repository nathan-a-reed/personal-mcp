from aws_lambda_powertools import Logger, Metrics

# Both are configured once per Lambda environment and flushed by the handler's decorators.
logger = Logger(service="personal-mcp")
metrics = Metrics(namespace="PersonalMcp", service="personal-mcp")
