# Local D4 template checks, using the project's existing cfn-lint environment.
[CmdletBinding()]
param(
    [ValidateNotNullOrEmpty()]
    [string]$TemplatePath
)

$ErrorActionPreference = 'Stop'
if (-not $PSBoundParameters.ContainsKey('TemplatePath')) {
    $TemplatePath = Join-Path $PSScriptRoot '..\infra\cloudformation\phase-d2\novamind-aiagent-smoke-dev.yaml'
}
$template = (Resolve-Path -LiteralPath $TemplatePath).Path
$python = Join-Path $PSScriptRoot '..\.venv-cfnlint\Scripts\python.exe'
$cfnlint = Join-Path $PSScriptRoot '..\.venv-cfnlint\Scripts\cfn-lint.exe'

if ((Get-Item -LiteralPath $template).Length -gt 51200) {
    throw 'STOP: Template exceeds direct upload size limit'
}

& $cfnlint --regions us-east-1 -t $template
if ($LASTEXITCODE -ne 0) {
    throw 'STOP: CloudFormation lint failed'
}

$validator = @'
import re
import sys
import yaml

class CFNLoader(yaml.SafeLoader):
    pass

def construct_cfn_tag(loader, tag, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {"!" + tag: value}

CFNLoader.add_multi_constructor("!", construct_cfn_tag)

with open(sys.argv[1], encoding="utf-8-sig") as handle:
    template = yaml.load(handle, Loader=CFNLoader)

if not isinstance(template, dict):
    raise SystemExit("STOP: Invalid CloudFormation template")

if "Transform" in template:
    raise SystemExit("STOP: CloudFormation transforms not approved")

expected_parameters = {
    "DeploymentApproval",
    "ProjectPrefix",
    "Environment",
    "FrontendBucketName",
    "ArtifactBucketName",
    "HealthArtifactS3Key",
    "HealthArtifactS3ObjectVersion",
    "LogRetentionInDays",
}

expected_resources = {
    "FrontendBucket": "AWS::S3::Bucket",
    "FrontendOriginAccessControl": "AWS::CloudFront::OriginAccessControl",
    "SmokeDistribution": "AWS::CloudFront::Distribution",
    "FrontendBucketPolicy": "AWS::S3::BucketPolicy",
    "HealthFunctionRole": "AWS::IAM::Role",
    "HealthFunctionLogGroup": "AWS::Logs::LogGroup",
    "ApiAccessLogGroup": "AWS::Logs::LogGroup",
    "HealthFunction": "AWS::Lambda::Function",
    "HealthApi": "AWS::ApiGatewayV2::Api",
    "HealthIntegration": "AWS::ApiGatewayV2::Integration",
    "HealthRoute": "AWS::ApiGatewayV2::Route",
    "HealthStage": "AWS::ApiGatewayV2::Stage",
    "HealthInvokePermission": "AWS::Lambda::Permission",
}

parameters = template.get("Parameters", {})
resources = template.get("Resources", {})

if set(parameters) != expected_parameters:
    raise SystemExit("STOP: Eight-parameter contract mismatch")

if set(resources) != set(expected_resources):
    raise SystemExit("STOP: Thirteen-resource contract mismatch")

for logical_id, expected_type in expected_resources.items():
    resource = resources[logical_id]
    if resource.get("Type") != expected_type:
        raise SystemExit("STOP: Resource type mismatch: " + logical_id)
    if resource.get("Condition") != "IsApproved":
        raise SystemExit("STOP: Approval condition missing: " + logical_id)

condition = template.get("Conditions", {}).get("IsApproved")
equals = None
if isinstance(condition, dict):
    equals = condition.get("!Equals", condition.get("Fn::Equals"))

if not isinstance(equals, list) or len(equals) != 2:
    raise SystemExit("STOP: Approval condition mismatch")

if equals[0] not in (
    {"!Ref": "DeploymentApproval"},
    {"Ref": "DeploymentApproval"},
) or equals[1] != "D2-APPROVED":
    raise SystemExit("STOP: Approval gate changed")

function = resources["HealthFunction"]
properties = function.get("Properties", {})

if "ReservedConcurrentExecutions" in properties:
    raise SystemExit("STOP: Reserved Lambda concurrency still declared")

code = properties.get("Code", {})

def is_ref(value, name):
    return value in ({"!Ref": name}, {"Ref": name})


for field, parameter in {"S3Bucket": "ArtifactBucketName", "S3Key": "HealthArtifactS3Key"}.items():
    if not is_ref(code.get(field), parameter):
        raise SystemExit("STOP: Lambda S3 code reference mismatch: " + field)

version_parameter = "HealthArtifactS3ObjectVersion"
version = code.get("S3ObjectVersion")
if not is_ref(version, version_parameter):
    # Only omit the version when the optional version parameter is empty.
    def intrinsic(value, tag):
        if isinstance(value, dict) and len(value) == 1:
            return value.get("!" + tag, value.get("Fn::" + tag))
        return None

    branches = intrinsic(version, "If")
    guard = intrinsic(template["Conditions"].get("HasArtifactVersion"), "Not")
    comparison = intrinsic(guard[0], "Equals") if isinstance(guard, list) and len(guard) == 1 else None
    if not (
        isinstance(branches, list)
        and len(branches) == 3
        and branches[0] == "HasArtifactVersion"
        and is_ref(branches[1], version_parameter)
        and is_ref(branches[2], "AWS::NoValue")
        and isinstance(comparison, list)
        and len(comparison) == 2
        and is_ref(comparison[0], version_parameter)
        and comparison[1] == ""
    ):
        raise SystemExit("STOP: Lambda S3 code reference mismatch: S3ObjectVersion")

pattern = parameters["HealthArtifactS3ObjectVersion"].get("AllowedPattern")

if not isinstance(pattern, str) or re.fullmatch(
    pattern, "k7BBlBkefuervQC5.J0h8yOLGdsop.KC"
) is None:
    raise SystemExit("STOP: S3 VersionId not accepted by template")

print("PASS: Exactly 13 expected resources")
print("PASS: Exactly 8 expected parameters")
print("PASS: Every resource has the approval condition")
print("PASS: Lambda S3 references preserved")
print("PASS: ReservedConcurrentExecutions absent")
print("PASS: No CloudFormation transforms")
'@

# Windows PowerShell 5.1 strips embedded quotes from a native -c argument.
$validator | & $python - $template
if ($LASTEXITCODE -ne 0) {
    throw 'STOP: Local infrastructure contract validation failed'
}
