<#
.SYNOPSIS
    Gives a Siegeless playbook's managed identity the permissions it needs, and nothing else.
.DESCRIPTION
    Run once after deploying a Siegeless playbook, as a Global Administrator or Privileged Role Administrator of the
    tenant. The script assigns application permissions (Microsoft Graph, or Microsoft Defender for Endpoint for
    Siegeless-IsolateDevice) to the playbook's system-assigned managed identity and gives it the Microsoft Sentinel
    Responder role on the workspace's resource group, so that it can read the incident and add its comment. Assignments
    that already exist are left as they are, so the script can be run again. It prints each change it makes.
    The permissions follow from which Siegeless playbook it is (the workflow's hidden-SentinelTemplateName tag, so a
    playbook deployed under another name gets the same permissions).
.PARAMETER IncludePrivilegedAuthenticationAdministrator
    Siegeless-ContainUser only. Also assigns the Privileged Authentication Administrator directory role. Microsoft Graph
    requires it before an app can block the sign-in of an account that holds an administrator role. Leave it out if the
    playbook should only act on accounts without administrator roles.
.EXAMPLE
    ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <id> -ResourceGroupName rg-sentinel -PlaybookName Siegeless-ContainUser
.EXAMPLE
    ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <id> -ResourceGroupName rg-sentinel -PlaybookName Siegeless-IsolateDevice
#>
param(
    [Parameter(Mandatory)][string]$SubscriptionId,
    [Parameter(Mandatory)][string]$ResourceGroupName,
    [string]$PlaybookName = 'Siegeless-ContainUser',
    [string]$WorkspaceResourceGroupName = $ResourceGroupName,
    [switch]$IncludePrivilegedAuthenticationAdministrator
)
$ErrorActionPreference = 'Stop'
# The Microsoft Graph application permissions each Siegeless playbook needs, and nothing more.
$permissionsByPlaybook = @{
    'Siegeless-ContainUser'   = @('User.Read.All', 'User.RevokeSessions.All', 'User.EnableDisableAccount.All', 'RoleManagement.Read.Directory')
    'Siegeless-BlockAddress'  = @('Policy.Read.All', 'Policy.ReadWrite.ConditionalAccess')
    'Siegeless-PostToTeams'   = @()
    'Siegeless-IsolateDevice' = @()
}
# The Microsoft Defender for Endpoint (WindowsDefenderATP) application permissions, for the one playbook that needs them.
$defenderPermissionsByPlaybook = @{
    'Siegeless-IsolateDevice' = @('Machine.Read.All', 'Machine.Isolate')
}
$graphAppId = '00000003-0000-0000-c000-000000000000'
$defenderAppId = 'fc780465-2017-40d4-a0c5-307022471b92'
Import-Module Az.Accounts, Az.Resources, Microsoft.Graph.Applications, Microsoft.Graph.Identity.Governance
Connect-AzAccount -Subscription $SubscriptionId | Out-Null
$playbook = Get-AzResource -ResourceGroupName $ResourceGroupName -ResourceType 'Microsoft.Logic/workflows' -Name $PlaybookName -ExpandProperties
$principalId = $playbook.Identity.PrincipalId
if (-not $principalId) { throw "The playbook $PlaybookName has no system-assigned managed identity." }
$template = if ($playbook.Tags) { $playbook.Tags['hidden-SentinelTemplateName'] }
if (-not $template) { $template = $PlaybookName }
if (-not $permissionsByPlaybook.ContainsKey($template)) { throw "$PlaybookName is not a Siegeless playbook this script knows." }
$GraphPermissions = $permissionsByPlaybook[$template]
$DefenderPermissions = if ($defenderPermissionsByPlaybook.ContainsKey($template)) { $defenderPermissionsByPlaybook[$template] } else { @() }
if ($IncludePrivilegedAuthenticationAdministrator -and $template -ne 'Siegeless-ContainUser') {
    throw 'The Privileged Authentication Administrator role is only for Siegeless-ContainUser.'
}
function Grant-AppRoles([string]$ResourceAppId, [string]$Label, [string[]]$Permissions, $Existing) {
    $resource = Get-MgServicePrincipal -Filter "appId eq '$ResourceAppId'"
    if (-not $resource) { throw "$Label has no service principal in this tenant." }
    foreach ($permission in $Permissions) {
        $role = $resource.AppRoles | Where-Object { $_.Value -eq $permission -and $_.AllowedMemberTypes -contains 'Application' }
        if (-not $role) { throw "$Label has no application permission named $permission." }
        if ($Existing | Where-Object { $_.AppRoleId -eq $role.Id -and $_.ResourceId -eq $resource.Id }) { "$Label $permission was already granted"; continue }
        New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $principalId -PrincipalId $principalId -ResourceId $resource.Id -AppRoleId $role.Id | Out-Null
        "$Label $permission granted"
    }
}
if ($GraphPermissions.Count -gt 0 -or $DefenderPermissions.Count -gt 0 -or $IncludePrivilegedAuthenticationAdministrator) {
    Connect-MgGraph -Scopes 'AppRoleAssignment.ReadWrite.All', 'Application.Read.All', 'RoleManagement.ReadWrite.Directory' -NoWelcome
    $existing = @(Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $principalId -All)
    if ($GraphPermissions.Count -gt 0) { Grant-AppRoles $graphAppId 'Microsoft Graph' $GraphPermissions $existing } else { "$template needs no Microsoft Graph permission" }
    if ($DefenderPermissions.Count -gt 0) { Grant-AppRoles $defenderAppId 'Microsoft Defender for Endpoint' $DefenderPermissions $existing }
} else { "$template needs no Microsoft Graph or Defender for Endpoint permission" }
$scope = "/subscriptions/$SubscriptionId/resourceGroups/$WorkspaceResourceGroupName"
if (Get-AzRoleAssignment -ObjectId $principalId -RoleDefinitionName 'Microsoft Sentinel Responder' -Scope $scope -ErrorAction SilentlyContinue) {
    'Microsoft Sentinel Responder was already granted'
} else {
    New-AzRoleAssignment -ObjectId $principalId -RoleDefinitionName 'Microsoft Sentinel Responder' -Scope $scope | Out-Null
    "Microsoft Sentinel Responder granted on $WorkspaceResourceGroupName"
}
if ($IncludePrivilegedAuthenticationAdministrator) {
    $definition = Get-MgRoleManagementDirectoryRoleDefinition -Filter "displayName eq 'Privileged Authentication Administrator'"
    $assigned = Get-MgRoleManagementDirectoryRoleAssignment -Filter "principalId eq '$principalId' and roleDefinitionId eq '$($definition.Id)'"
    if ($assigned) { 'Privileged Authentication Administrator was already assigned' }
    else {
        New-MgRoleManagementDirectoryRoleAssignment -PrincipalId $principalId -RoleDefinitionId $definition.Id -DirectoryScopeId '/' | Out-Null
        'Privileged Authentication Administrator assigned'
    }
}
