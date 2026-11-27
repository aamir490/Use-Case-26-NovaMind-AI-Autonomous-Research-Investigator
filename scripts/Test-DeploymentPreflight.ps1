[CmdletBinding()]
param(
    [string]$ProjectPrefix = "ai-agent-novamind",
    [string]$Environment = "dev",
    [string]$Profile = "novamind",
    [string]$Region = "us-east-1",
    [string]$ExpectedAccountId = "357001292388",
    [string]$DeploymentApproval = "",
    [bool]$AuthenticationEnabled = $false,
    [string[]]$ProposedBillableResources = @(),
    [string[]]$ResourceReferences = @(),
    [switch]$LiveIdentityCheck
)

$ErrorActionPreference = "Stop"
$expectedPrefix = "ai-agent-novamind"
$expectedProfile = "novamind"
$expectedRegion = "us-east-1"
$expectedAccountId = "357001292388"
$validEnvironments = @("dev", "staging", "prod")
$legacyMarkers = @("novamind-crp", "customer-resolution", "customer resolution")

function Assert-PreflightValue {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw $Message }
}

Assert-PreflightValue ($ProjectPrefix -eq $expectedPrefix) "Unexpected project prefix."
Assert-PreflightValue ($validEnvironments -contains $Environment) "Unexpected environment."
Assert-PreflightValue ($Profile -eq $expectedProfile) "Unexpected AWS profile."
Assert-PreflightValue ($Region -eq $expectedRegion) "Unexpected AWS region."
Assert-PreflightValue ($ExpectedAccountId -eq $expectedAccountId -and $ExpectedAccountId -match '^\d{12}$') "Unexpected AWS account identifier."
if ($Environment -eq "prod") {
    Assert-PreflightValue $AuthenticationEnabled "Production requires authentication enabled."
}
foreach ($reference in $ResourceReferences) {
    foreach ($marker in $legacyMarkers) {
        Assert-PreflightValue (-not $reference.ToLowerInvariant().Contains($marker)) "Legacy project resource reference is prohibited."
    }
}
if ($ProposedBillableResources.Count -gt 0) {
    Assert-PreflightValue (-not [string]::IsNullOrWhiteSpace($DeploymentApproval)) "Billable resources require deployment approval."
}
if ($LiveIdentityCheck) {
    throw "Live identity verification is not implemented in Phase 4B1 and requires separate approval."
}

[pscustomobject]@{
    Mode = "offline-read-only"
    ProjectPrefix = $ProjectPrefix
    Environment = $Environment
    Profile = $Profile
    Region = $Region
    ExpectedAccountId = $ExpectedAccountId
    DeploymentApproval = $DeploymentApproval
    BillableResources = $ProposedBillableResources
    IdentityVerified = $false
    Message = "Offline checks passed. This does not verify AWS identity and performs no AWS operation."
}
