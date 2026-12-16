<#
.SYNOPSIS
    Grants the Malanta-PreventiveResponse-MDE playbook's managed identity the Microsoft Defender for Endpoint
    Ti.ReadWrite.All application permission, so it can create and delete Defender for Endpoint indicators.

.DESCRIPTION
    Managed identities cannot be granted application permissions in the Azure portal. This script does it through
    Microsoft Graph with the Azure CLI. Run it once after deploying the playbook, signed in (az login; Cloud Shell is
    signed in already) as an Application Administrator, Cloud Application Administrator or Privileged Role Administrator
    (or a Global Administrator): for an API other than Microsoft Graph, such as Defender for Endpoint, these Microsoft
    Entra roles can grant application permissions. Running it again does nothing when the permission is already there.
    It doesn't change the Azure CLI's default subscription.

.EXAMPLE
    ./Grant-MdePermission.ps1 -ResourceGroupName rg-sentinel

.EXAMPLE
    ./Grant-MdePermission.ps1 -ResourceGroupName rg-sentinel -PlaybookName Malanta-PreventiveResponse-MDE -SubscriptionId 00000000-0000-0000-0000-000000000000 -WhatIf
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)] [ValidateNotNullOrEmpty()] [string] $ResourceGroupName,
    [ValidateNotNullOrEmpty()] [string] $PlaybookName = "Malanta-PreventiveResponse-MDE",
    [string] $SubscriptionId
)
$ErrorActionPreference = "Stop"
$WindowsDefenderAtpAppId = "fc780465-2017-40d4-a0c5-307022471b92"   # Microsoft Defender for Endpoint API (WindowsDefenderATP)

# Runs the Azure CLI and stops on a non-zero exit code (PowerShell doesn't stop on native command failures by default).
# A simple function (no param block), so arguments such as -g and -o pass through to az unchanged.
function Invoke-Az {
    $output = & az @args
    if ($LASTEXITCODE -ne 0) { throw "az $($args[0..1] -join ' ') failed (exit code $LASTEXITCODE). Are you signed in (az login) with the right account?" }
    return $output
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw "The Azure CLI (az) is required. Cloud Shell has it." }
$subscriptionArgs = if ($SubscriptionId) { @("--subscription", $SubscriptionId) } else { @() }
$graph = (Invoke-Az cloud show --query endpoints.microsoftGraphResourceId -o tsv).TrimEnd("/")

$principalId = Invoke-Az resource show -g $ResourceGroupName -n $PlaybookName --resource-type Microsoft.Logic/workflows --query identity.principalId -o tsv @subscriptionArgs
if (-not $principalId) { throw "Playbook $PlaybookName in $ResourceGroupName has no system-assigned managed identity." }

$mdeSpId = Invoke-Az ad sp show --id $WindowsDefenderAtpAppId --query id -o tsv
$appRoleId = Invoke-Az ad sp show --id $WindowsDefenderAtpAppId --query "appRoles[?value=='Ti.ReadWrite.All'].id | [0]" -o tsv
if (-not $mdeSpId -or -not $appRoleId) { throw "Microsoft Defender for Endpoint is not available in this tenant." }

$existing = [int](Invoke-Az rest --method GET --uri "$graph/v1.0/servicePrincipals/$principalId/appRoleAssignments" --query "value[?appRoleId=='$appRoleId' && resourceId=='$mdeSpId'] | length(@)" -o tsv)
if ($existing -gt 0) {
    Write-Host "Ti.ReadWrite.All is already granted to $PlaybookName ($principalId)."
    return
}

if ($PSCmdlet.ShouldProcess("$PlaybookName ($principalId)", "Grant Defender for Endpoint Ti.ReadWrite.All")) {
    $body = @{ principalId = $principalId; resourceId = $mdeSpId; appRoleId = $appRoleId } | ConvertTo-Json -Compress
    $bodyFile = New-TemporaryFile
    try {
        Set-Content -Path $bodyFile -Value $body
        Invoke-Az rest --method POST --uri "$graph/v1.0/servicePrincipals/$principalId/appRoleAssignments" --headers "Content-Type=application/json" --body "@$bodyFile" | Out-Null
    } finally {
        Remove-Item $bodyFile -Force -ErrorAction SilentlyContinue
    }
    Write-Host "Granted Defender for Endpoint Ti.ReadWrite.All to $PlaybookName ($principalId). It can take a few minutes to take effect."
}
