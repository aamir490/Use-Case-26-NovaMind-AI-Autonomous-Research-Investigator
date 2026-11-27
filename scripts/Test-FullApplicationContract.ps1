# Offline validation for the separate Phase 3 full-application stack.
[CmdletBinding()]
param(
    [string]$TemplatePath
)

$ErrorActionPreference = 'Stop'
if (-not $PSBoundParameters.ContainsKey('TemplatePath')) {
    $TemplatePath = Join-Path $PSScriptRoot '..\infra\cloudformation\phase3\ai-agent-novamind-application-dev.yaml'
}
$template = (Resolve-Path -LiteralPath $TemplatePath).Path
$python = Join-Path $PSScriptRoot '..\.venv-cfnlint\Scripts\python.exe'
$cfnlint = Join-Path $PSScriptRoot '..\.venv-cfnlint\Scripts\cfn-lint.exe'

& $cfnlint --regions us-east-1 -t $template
if ($LASTEXITCODE -ne 0) { throw 'STOP: Full application CloudFormation lint failed' }

$validator = @'
import sys
import yaml

class Loader(yaml.SafeLoader):
    pass

def intrinsic(loader, tag, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {"!" + tag: value}

Loader.add_multi_constructor("!", intrinsic)
with open(sys.argv[1], encoding="utf-8-sig") as handle:
    template = yaml.load(handle, Loader=Loader)

resources = template.get("Resources", {})
if len(resources) != 22:
    raise SystemExit("STOP: Full application must contain exactly 22 isolated resources")
for logical_id, resource in resources.items():
    if resource.get("Condition") != "IsApproved":
        raise SystemExit("STOP: Approval condition missing: " + logical_id)

conditions = template.get("Conditions", {})
if conditions.get("IsApproved") != {"!Equals": [{"!Ref": "DeploymentApproval"}, "FULL-APP-APPROVED"]}:
    raise SystemExit("STOP: Full application approval gate changed")

routes = {
    resource.get("Properties", {}).get("RouteKey")
    for resource in resources.values()
    if resource.get("Type") == "AWS::ApiGatewayV2::Route"
}
if routes != {
    "GET /health",
    "POST /private/research",
    "OPTIONS /private/research",
    "GET /private/admin/status",
    "OPTIONS /private/admin/status",
    "GET /private/admin/research-metrics",
    "OPTIONS /private/admin/research-metrics",
}:
    raise SystemExit("STOP: Full application route inventory changed")

role = resources["ApplicationRole"]["Properties"]
statements = role["Policies"][0]["PolicyDocument"]["Statement"]
concrete_statements = []
for statement in statements:
    conditional = statement.get("!If") if isinstance(statement, dict) else None
    if isinstance(conditional, list):
        concrete_statements.extend(
            candidate for candidate in conditional[1:] if isinstance(candidate, dict) and "Action" in candidate
        )
    elif isinstance(statement, dict) and "Action" in statement:
        concrete_statements.append(statement)
actions = {
    action
    for statement in concrete_statements
    for action in ([statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"])
}
expected = {
    "logs:CreateLogStream",
    "logs:PutLogEvents",
    "dynamodb:GetItem",
    "dynamodb:DescribeTable",
    "bedrock:Retrieve",
    "bedrock:GetKnowledgeBase",
    "bedrock:InvokeModel",
    "bedrock:InvokeModelWithResponseStream",
    "cloudwatch:PutMetricData",
    "cloudwatch:GetMetricData",
    "bedrock-agentcore:InvokeAgentRuntime",
    "bedrock-agentcore:GetAgentRuntime",
}
metric_statements = {
    statement.get("Sid"): statement
    for statement in concrete_statements
    if statement.get("Sid") in {"PublishMeasuredResearchMetrics", "ReadMeasuredResearchMetrics"}
}
if (
    actions != expected
    or set(metric_statements) != {"PublishMeasuredResearchMetrics", "ReadMeasuredResearchMetrics"}
    or any(
        statement.get("Resource") == "*"
        for statement in concrete_statements
        if statement.get("Sid") not in metric_statements
    )
    or metric_statements["PublishMeasuredResearchMetrics"].get("Condition", {}).get("StringEquals", {}).get(
        "cloudwatch:namespace"
    ) != "NovaMindAI/Research"
):
    raise SystemExit("STOP: Full application IAM scope changed")

function = resources["ApplicationFunction"]["Properties"]
if function.get("Handler") != "lambda_application.handler" or "ReservedConcurrentExecutions" in function:
    raise SystemExit("STOP: Full application Lambda contract changed")
environment = function.get("Environment", {}).get("Variables", {})
required_true = {
    "NOVAMIND_AUTH_ENABLED",
    "NOVAMIND_COGNITO_JWKS_REFRESH_ENABLED",
    "NOVAMIND_RAG_ENABLED",
    "NOVAMIND_AGENTIC_RAG_ENABLED",
    "NOVAMIND_RUNTIME_API_ONLY",
}
if any(environment.get(name) != "true" for name in required_true):
    raise SystemExit("STOP: Full application fail-closed configuration changed")

print("PASS: 22 separate full-application resources")
print("PASS: Every full-application resource is approval gated")
print("PASS: Public route inventory is constrained")
print("PASS: Runtime IAM actions and resources are scoped")
print("PASS: Authentication and private RAG are mandatory")
'@

$validator | & $python - $template
if ($LASTEXITCODE -ne 0) { throw 'STOP: Full application contract validation failed' }
