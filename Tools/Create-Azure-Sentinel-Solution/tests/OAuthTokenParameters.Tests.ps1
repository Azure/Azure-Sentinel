#Requires -Version 7.0
<#
.SYNOPSIS
Tests OAuth2 token endpoint parameter packaging without deploying Azure resources.
.DESCRIPTION
Run with:
pwsh -NoProfile -File Tools\Create-Azure-Sentinel-Solution\tests\OAuthTokenParameters.Tests.ps1
#>
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\common\createCCPConnector.ps1')

function Assert-Equal($Actual, $Expected) {
    $actualJson = ConvertTo-Json -InputObject $Actual -Depth 100 -Compress
    $expectedJson = ConvertTo-Json -InputObject $Expected -Depth 100 -Compress
    if ($actualJson -cne $expectedJson) {
        throw "Expected: $expectedJson`nActual:   $actualJson"
    }
}

function Get-PackagedFixture([switch]$OmitParameters, $TokenParameters) {
    $pollerPath = Join-Path $PSScriptRoot '..\..\..\Solutions\Box\Data Connectors\BoxEvents_ccp\BoxEvents_DataConnectorPoller.json'
    $resource = Get-Content $pollerPath -Raw | ConvertFrom-Json
    if ($OmitParameters) {
        $resource.properties.auth.PSObject.Properties.Remove('tokenEndpointQueryParameters')
    }
    elseif ($PSBoundParameters.ContainsKey('TokenParameters')) {
        $resource.properties.auth.tokenEndpointQueryParameters = $TokenParameters
    }
    $templateContentConnections = [pscustomobject]@{
        properties = [pscustomobject]@{
            mainTemplate = [pscustomobject]@{ parameters = [pscustomobject]@{} }
        }
    }
    CreateRestApiPollerResourceProperties $resource $templateContentConnections 'dataConnectors'
    return [pscustomobject]@{
        Resource = $resource
        Template = $templateContentConnections.properties.mainTemplate
    }
}

$tests = [ordered]@{
    'Box enterprise subject is bound to an ARM parameter while literal subject type is preserved' = {
        $result = Get-PackagedFixture
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.box_subject_id "[[parameters('boxEnterpriseId')]"
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.box_subject_type 'enterprise'
        Assert-Equal $result.Template.parameters.boxEnterpriseId.type 'securestring'
        Assert-Equal $result.Resource.properties.auth.clientId "[[parameters('clientId')]"
        Assert-Equal $result.Resource.properties.auth.clientSecret "[[parameters('clientSecret')]"
    }
    'Composite token parameters bind every placeholder and preserve literal values' = {
        $result = Get-PackagedFixture -TokenParameters ([pscustomobject]@{
            audience = "https://{{tenant_name}}.example.com/{{resourceId}}"
            literal = 'enterprise'
            numeric = 10
            enabled = $true
        })
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.audience "[[concat('https://',parameters('tenant_name'),'.example.com/',parameters('resourceId'))]"
        Assert-Equal $result.Template.parameters.tenant_name.type 'securestring'
        Assert-Equal $result.Template.parameters.resourceId.type 'securestring'
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.numeric 10
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.enabled $true
        Assert-Equal $result.Resource.properties.auth.tokenEndpointQueryParameters.literal 'enterprise'
    }
    'Absent and empty token parameters remain unchanged' = {
        $absent = Get-PackagedFixture -OmitParameters
        Assert-Equal @($absent.Resource.properties.auth.PSObject.Properties.Name -contains 'tokenEndpointQueryParameters') @($false)
        $empty = Get-PackagedFixture -TokenParameters ([pscustomobject]@{})
        Assert-Equal $empty.Resource.properties.auth.tokenEndpointQueryParameters ([pscustomobject]@{})
    }
}

$failures = 0
foreach ($test in $tests.GetEnumerator()) {
    try {
        & $test.Value
        Write-Host "PASS: $($test.Key)"
    }
    catch {
        $failures++
        Write-Host "FAIL: $($test.Key)`n$($_.Exception.Message)"
    }
}
Write-Host "$($tests.Count - $failures)/$($tests.Count) tests passed."
if ($failures) { throw "$failures OAuth token parameter regression test(s) failed." }
