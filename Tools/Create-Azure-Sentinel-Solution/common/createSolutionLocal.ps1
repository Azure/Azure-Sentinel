
param(
    [string]$SolutionDataFolderPath = $null,
    [ValidateSet("catalog", "local")]
    [string]$VersionMode = "catalog",
    [ValidateSet("none", "patch", "minor", "major")]
    [string]$VersionBump = "patch",
    [string]$TargetVersion = $null,
    [string]$EntryPointName = "Local",
    [string]$DefaultInputPath = $null,
    [string]$ToolkitRootPath = $null,
    [bool]$IncludeXdrDetections = $false,
    [bool]$EnforceV31Versions = $false,
    [switch]$SkipAttributionLookup,
    [ValidateSet("arm-ttk", "lab-deployment")]
    [string]$ArmValidationMethod = "arm-ttk"
)

Write-Host "=======Starting Package Creation using $EntryPointName tool========="
Write-Host "Version Mode: $VersionMode"
if ($VersionMode -eq "local") {
    Write-Host "Version Bump Type: $VersionBump"
}

if ($null -eq $SolutionDataFolderPath -or $SolutionDataFolderPath -eq '') {
    $path = Read-Host "Enter solution data folder path "
}
else {
    $path = $SolutionDataFolderPath
    Write-Host "Solution Data folder path specified is : $path"
}

$defaultPackageVersion = "3.0.0" # for templateSpec this will be 2.0.0
Write-Host "Path $path, DefaultPackageVersion is $defaultPackageVersion"

if ($path.length -eq 0) {
    # path is not provided so check first file from input folder
    $path = $DefaultInputPath

    $inputFile = $(Get-ChildItem $path)
    if ($inputFile.Count -gt 0) {
        $inputFile = $inputFile[0]
        $inputJsonPath = Join-Path -Path $path -ChildPath "$($inputFile.Name)"

        $contentToImport = Get-Content -Raw $inputJsonPath | Out-String | ConvertFrom-Json
        # BELOW LINE MAKES USE OF BASEPATH FROM DATA FILE AND ADDS DATA FOLDER NAME.
        $path = $contentToImport.BasePath + "/Data"
    }
    else {
        Write-Host "Path is not specified and the $EntryPointName input folder does not contain an input file."
    }
}

$resolvedPath = Resolve-Path -LiteralPath $path -ErrorAction SilentlyContinue
if ($null -eq $resolvedPath) {
    Write-Host "Solution data folder path does not exist: $path"
    exit 1
}
$path = $resolvedPath.Path

$path = $path.Replace('\', '/')
$indexOfSolutions = $path.IndexOf('Solutions')

if ($indexOfSolutions -le 0) {
    Write-Host "Please provide data folder path from Solutions folder!"
    exit 1
}
else {
    $hasDataFolder = $path -like '*/data'
    if ($hasDataFolder) {
        # DATA FOLDER PRESENT
        $dataFolderIndex = $path.LastIndexOf("/data", [StringComparison]"CurrentCultureIgnoreCase")

        if ($dataFolderIndex -le 0) {
            Write-Host "Given path is not from Solutions data folders. Please provide data file path from Solution"
            exit 1
        }
        else {
            $dataFolderName = $path.Substring($dataFolderIndex + 1)
            $solutionName = $path.Substring($indexOfSolutions + 10, $dataFolderIndex - ($indexOfSolutions + 10))
            $solutionFolderBasePath = $path.Substring(0, $dataFolderIndex)

            # GET DATA FOLDER FILE NAME
            $excluded = @("parameters.json", "parameter.json", "system_generated_metadata.json", "testParameters.json")
            $dataFileName = Get-ChildItem -Path "$solutionFolderBasePath\$dataFolderName\" -recurse -exclude $excluded | ForEach-Object -Process { [System.IO.Path]::GetFileName($_) }

            if ($dataFileName.Length -le 0) {
                Write-Host "Data File not present in given folder path!"
                exit 1
            }
        }
    }
    else {
        Write-Host "Data File not present in given folder path!"
        exit 1
    }
}

$solutionBasePath = $path.Substring(0, $indexOfSolutions + 10)
$repositoryBasePath = $path.Substring(0, $indexOfSolutions)
Write-Host "SolutionBasePath is $solutionBasePath, Solution Name $solutionName" 

$toolkitRoot = $repositoryBasePath
if (-not [string]::IsNullOrWhiteSpace($ToolkitRootPath)) {
    $resolvedToolkitRoot = Resolve-Path -LiteralPath $ToolkitRootPath -ErrorAction SilentlyContinue
    if ($null -eq $resolvedToolkitRoot) {
        Write-Error "V3.1 toolkit root does not exist: $ToolkitRootPath"
        exit 1
    }
    $toolkitRoot = $resolvedToolkitRoot.Path
}
if ($EntryPointName -eq "V3.1" -or $EnforceV31Versions) {
    $toolkitPaths = @(
        "Tools/Create-Azure-Sentinel-Solution/V3/createSolutionV3_1.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/createSolutionLocal.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/commonFunctions.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/get-ccp-details.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/summaryRules.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/contentDeploymentParameters.json",
        "Tools/Create-Azure-Sentinel-Solution/common/contentDeploymentParameters.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/templating/baseMainTemplate.json",
        "Tools/Create-Azure-Sentinel-Solution/common/templating/baseCreateUiDefinition.json",
        "Tools/Create-Azure-Sentinel-Solution/common/customDetections.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/customerUsageAttribution.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/AttributionMetadata.cs",
        "Tools/Create-Azure-Sentinel-Solution/common/versionPolicy.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/standardLogStreams.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/createCCPConnector.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/storageAccountDeploymentTemplate.ps1",
        "Tools/Create-Azure-Sentinel-Solution/common/eventGridManagedIdentityDeploymentTemplate.ps1",
        "Tools/Create-Azure-Sentinel-Solution/arm-ttk/download-arm-ttk.ps1",
        "Tools/Create-Azure-Sentinel-Solution/arm-ttk/run-arm-ttk-in-automation.ps1",
        "Tools/SentinelToXDRMigration/kql/rename-parser-bindings.cjs"
    )
    $missingToolkitPaths = @(
        $toolkitPaths | Where-Object {
            -not (Test-Path -LiteralPath (Join-Path $toolkitRoot $_) -PathType Leaf)
        }
    )
    if ($missingToolkitPaths.Count -gt 0) {
        Write-Error "V3.1 toolkit root is incomplete: $toolkitRoot; missing $($missingToolkitPaths -join ', ')"
        exit 1
    }
}

$isPipelineRun = $false

$commonFunctionsFilePath = Join-Path $toolkitRoot "Tools/Create-Azure-Sentinel-Solution/common/commonFunctions.ps1"
$getccpDetailsFilePath = Join-Path $toolkitRoot "Tools/Create-Azure-Sentinel-Solution/common/get-ccp-details.ps1"

. $commonFunctionsFilePath # load common functions
. $getccpDetailsFilePath # load ccp functions
if ($EnforceV31Versions) {
    $v31VersionPolicy = @{ Errors = [System.Collections.Generic.List[string]]::new() }
}
if (-not [string]::IsNullOrWhiteSpace($TargetVersion)) {
    if (-not $EnforceV31Versions -or $VersionMode -ne "local") {
        throw "TargetVersion is supported only by local V3.1 packaging."
    }
    if ($VersionBump -ne "none") {
        throw "TargetVersion cannot be combined with a version bump."
    }
    Assert-V31TargetVersion -Version $TargetVersion
}

# Load catalog API functions only if using catalog mode
if ($VersionMode -eq "catalog") {
    $catalogAPIFilePath = Join-Path $toolkitRoot ".script/package-automation/catalogAPI.ps1"
    . $catalogAPIFilePath # load catalog api functions
}

# Function to increment version based on bump type (for local mode)
function GetIncrementedVersion($version, $bumpType = "patch") {
    if ([string]::IsNullOrWhiteSpace($version)) {
        Write-Host "Warning: Version is null or empty, using default 1.0.0"
        $version = "1.0.0"
    }
    
    $versionParts = $version.split(".")
    
    # Ensure we have at least 3 parts (major.minor.patch)
    if ($versionParts.Length -lt 3) {
        Write-Host "Warning: Version format invalid, padding with zeros"
        while ($versionParts.Length -lt 3) {
            $versionParts += "0"
        }
    }
    
    $major = $versionParts[0].Trim()
    $minor = $versionParts[1].Trim()
    $patch = $versionParts[2].Trim()
    
    # Convert to integers with error handling
    try {
        [int]$majorInt = [Convert]::ToInt32($major)
        [int]$minorInt = [Convert]::ToInt32($minor)
        [int]$patchInt = [Convert]::ToInt32($patch)
    }
    catch {
        Write-Host "Error: Cannot convert version parts to integers. Version: $version, Parts: $($versionParts -join ', ')"
        Write-Host "Using fallback version 1.0.0"
        $majorInt = 1
        $minorInt = 0
        $patchInt = 0
    }
    
    $originalMajor = $majorInt
    $originalMinor = $minorInt
    $originalPatch = $patchInt
    
    switch ($bumpType.ToLower().Trim()) {
        "none" {
            Write-Host "Keeping current version: $originalMajor.$originalMinor.$originalPatch"
        }
        "major" { 
            $majorInt += 1
            $minorInt = 0
            $patchInt = 0
            Write-Host "Incrementing MAJOR version: $originalMajor.$originalMinor.$originalPatch -> $majorInt.$minorInt.$patchInt"
        }
        "minor" { 
            $minorInt += 1
            $patchInt = 0
            Write-Host "Incrementing MINOR version: $originalMajor.$originalMinor.$originalPatch -> $majorInt.$minorInt.$patchInt"
        }
        "patch" { 
            $patchInt += 1
            Write-Host "Incrementing PATCH version: $originalMajor.$originalMinor.$originalPatch -> $majorInt.$minorInt.$patchInt"
        }
        default { 
            $patchInt += 1
            Write-Host "Incrementing PATCH version (default): $originalMajor.$originalMinor.$originalPatch -> $majorInt.$minorInt.$patchInt"
        }
    }
    
    return "$majorInt.$minorInt.$patchInt"
}

# Function to get package version from local solution data file instead of Microsoft catalog
function GetLocalPackageVersion($defaultPackageVersion, $userInputPackageVersion, $packageVersionAttribute, $versionBumpType, $dataFilePath, $targetVersion) {
    Write-Host "Using local version from solution data file instead of Microsoft catalog (Bump type: $versionBumpType)"
    
    if ($packageVersionAttribute -and $null -ne $userInputPackageVersion -and $userInputPackageVersion -ne '') {
        Write-Host "Current version from data file: $userInputPackageVersion"
        
        # Validate version format before processing
        if ([string]::IsNullOrWhiteSpace($userInputPackageVersion)) {
            Write-Host "Warning: User input version is null or empty, using default"
            return $defaultPackageVersion
        }
        
        $versionParts = $userInputPackageVersion.split(".")
        if ($versionParts.Length -lt 3) {
            Write-Host "Warning: Invalid version format in data file: $userInputPackageVersion. Using default: $defaultPackageVersion"
            return $defaultPackageVersion
        }

        try {
            $userInputMajor = [int]$versionParts[0]
            $userInputMinor = [int]$versionParts[1]
            $userInputBuild = [int]$versionParts[2]
        }
        catch {
            Write-Host "Error: Cannot parse version numbers from: $userInputPackageVersion. Using default: $defaultPackageVersion"
            return $defaultPackageVersion
        }

        if (-not [string]::IsNullOrWhiteSpace($targetVersion)) {
            $incrementedVersion = $targetVersion
            Write-Host "Using explicitly selected V3.1 target version $incrementedVersion"
        }
        else {
            # Increment only when a release bump was requested.
            $incrementedVersion = GetIncrementedVersion $userInputPackageVersion $versionBumpType
            if ($versionBumpType -eq "none") {
                Write-Host "Package version remains $incrementedVersion for local validation"
            }
            else {
                Write-Host "Package version incremented to $incrementedVersion (from local solution data: $userInputPackageVersion)"
            }
        }
        
        # Persist the release version only when an increment was requested.
        if (-not $EnforceV31Versions -and $versionBumpType -ne "none" -and $null -ne $dataFilePath -and $dataFilePath -ne '') {
            try {
                Write-Host "Updating version in data file: $dataFilePath"
                $dataFileContent = Get-Content -Raw $dataFilePath | Out-String | ConvertFrom-Json
                $dataFileContent.Version = $incrementedVersion
                $updatedJson = $dataFileContent | ConvertTo-Json -Depth 100
                Set-Content -Path $dataFilePath -Value $updatedJson -Encoding UTF8
                Write-Host "Successfully updated version to $incrementedVersion in data file: $dataFilePath"
                
                # Also update the solution metadata file version if it exists
                $solutionDir = Split-Path $dataFilePath -Parent | Split-Path -Parent
                $metadataFile = $dataFileContent.Metadata
                if ($metadataFile) {
                    $metadataPath = Join-Path $solutionDir $metadataFile
                    if (Test-Path $metadataPath) {
                        try {
                            Write-Host "Updating version in solution metadata file: $metadataPath"
                            $metadataContent = Get-Content -Raw $metadataPath | Out-String | ConvertFrom-Json
                            $metadataContent.version = $incrementedVersion
                            $updatedMetadataJson = $metadataContent | ConvertTo-Json -Depth 100
                            Set-Content -Path $metadataPath -Value $updatedMetadataJson -Encoding UTF8
                            Write-Host "Successfully updated version to $incrementedVersion in metadata file: $metadataPath"
                        }
                        catch {
                            Write-Host "Warning: Could not update version in metadata file: $metadataPath. Error: $_" -ForegroundColor Yellow
                        }
                    }
                }
            }
            catch {
                Write-Host "Warning: Could not update version in data file: $dataFilePath. Error: $_" -ForegroundColor Yellow
            }
        }
        
        return $incrementedVersion
    }
    else {
        # No version specified in data file, use default
        Write-Host "Package version set to $defaultPackageVersion (default - no version in data file)"
        return $defaultPackageVersion
    }
}

try {
    $ccpDict = @();
    $ccpTablesFilePaths = @();
    $ccpTablesCounter = 1; 
    $isCCPConnector = $false;
    Assert-NoSolutionContentSymlinks -SolutionRoot $solutionFolderBasePath
    foreach ($inputFile in $(Get-ChildItem -Path "$solutionFolderBasePath\$dataFolderName\$dataFileName")) {
        $inputFileRelativePath = $inputFile.FullName.Substring($solutionFolderBasePath.Length).TrimStart('\', '/')
        $resolvedInputFile = Resolve-SolutionContentPath `
            -SolutionRoot $solutionFolderBasePath `
            -SolutionName $solutionName `
            -ContentPath $inputFileRelativePath `
            -RequireFile
        $contentToImport = Get-Content -LiteralPath $resolvedInputFile.FullPath -Raw -ErrorAction Stop | Out-String | ConvertFrom-Json
        Assert-NoOperationalContent -Content $contentToImport
        $solutionDisplayName = [string]$contentToImport.Name
        $catalogSolutionName = $solutionDisplayName
        Assert-SolutionName `
            -SolutionName $solutionDisplayName `
            -SelectedSolutionName $solutionName
        $metadataReference = Resolve-SolutionContentPath `
            -SolutionRoot $solutionFolderBasePath `
            -SolutionName $solutionName `
            -ContentPath ([string]$contentToImport.Metadata) `
            -RequireFile
        $metadataPath = $metadataReference.FullPath
        foreach ($property in $contentToImport.PSObject.Properties) {
            if ($property.Value -is [System.Array] -and
                $property.Name.ToLowerInvariant() -notin @(
                    'dependentdomainsolutionids', 'staticdataconnectorids',
                    'xdr detections', 'custom detections'
                )) {
                foreach ($reference in $property.Value) {
                    $null = Resolve-SolutionContentPath `
                        -SolutionRoot $solutionFolderBasePath `
                        -SolutionName $solutionName `
                        -ContentPath ([string]$reference) `
                        -RequireFile
                }
            }
        }

        $has1PConnectorProperty = [bool]($contentToImport.PSobject.Properties.Name -match "Is1PConnector")
        if ($has1PConnectorProperty) {
            $Is1PConnectorPropertyValue = [bool]($contentToImport.Is1PConnector)
            if ($Is1PConnectorPropertyValue) {
                # when true we terminate package creation.
                Write-Host "ERROR: Is1PConnector property is deprecated. Please use StaticDataConnector property. Refer link https://github.com/Azure/Azure-Sentinel/blob/master/Tools/Create-Azure-Sentinel-Solution/V3/README.md for more details!"
                exit 1;
            }
        }

        $basePath = $(if ($solutionBasePath) { $solutionBasePath } else { "https://raw.githubusercontent.com/Azure/Azure-Sentinel/master/" })
        $metadataAuthor = $contentToImport.Author.Split(" - ");
        if ($null -ne $metadataAuthor[1]) {
            $global:baseMainTemplate.variables | Add-Member -NotePropertyName "email" -NotePropertyValue $($metadataAuthor[1])
            $global:baseMainTemplate.variables | Add-Member -NotePropertyName "_email" -NotePropertyValue "[variables('email')]"
        }

        $baseMetadata = Get-Content -LiteralPath $metadataPath -Raw -ErrorAction Stop | Out-String | ConvertFrom-Json
        if ($null -eq $baseMetadata) {
            Write-Host "Please verify if the given path is correct and/or Solution folder name and Data file Name attribute value is correct!"
            exit 1
        }

        #================START: IDENTIFY PACKAGE VERSION=============
        $userInputPackageVersion = $contentToImport.version
        $packageVersionAttribute = [bool]($contentToImport.PSobject.Properties.Name -match "version")
        
        if ($VersionMode -eq "local") {
            # Use local version bumping
            $packageVersion = GetLocalPackageVersion $defaultPackageVersion $userInputPackageVersion $packageVersionAttribute $VersionBump $inputFile.FullName $TargetVersion
        }
        else {
            # Use catalog API for version management
            $solutionOfferId = $baseMetadata.offerId
            $offerId = "$solutionOfferId"
            $offerDetails = GetCatalogDetails $offerId
            $packageVersion = GetPackageVersion $defaultPackageVersion $offerId $offerDetails $packageVersionAttribute $userInputPackageVersion
        }
        
        Assert-V31SolutionVersion -SolutionName $solutionName -Version $packageVersion
        if ($packageVersion -ne $contentToImport.version) {
            $contentToImport.PSObject.Properties.Remove('version')
            $contentToImport | Add-Member -MemberType NoteProperty -Name 'version' -Value $packageVersion 
            Write-Host "Package version updated to $packageVersion"
        }

        $TemplateSpecAttribute = [bool]($contentToImport.PSobject.Properties.Name -match "TemplateSpec")
        if (!$TemplateSpecAttribute) {
            $contentToImport | Add-Member -MemberType NoteProperty -Name 'TemplateSpec' -Value $true
        }

        $major = $contentToImport.version.split(".")[0]
        if ($TemplateSpecAttribute -and $contentToImport.TemplateSpec -eq $false -and $major -gt 1) {
            $contentToImport.PSObject.Properties.Remove('TemplateSpec')
            $contentToImport | Add-Member -MemberType NoteProperty -Name 'TemplateSpec' -Value $true
        }
        #================END: IDENTIFY PACKAGE VERSION=============

        Write-Host "Package version identified is $packageVersion"

        if ($major -ge 3) {
            $templateSolutionName = Get-SolutionCatalogDisplayName -SelectedSolutionName $solutionName -DataFileName $solutionDisplayName -CurrentCatalogName $catalogSolutionName
            $global:baseMainTemplate.variables | Add-Member -NotePropertyName "_solutionName" -NotePropertyValue $templateSolutionName
            $global:baseMainTemplate.variables | Add-Member -NotePropertyName "_solutionVersion" -NotePropertyValue $contentToImport.version
        }

        $metadataAuthor = $contentToImport.Author.Split(" - ");

        $global:solutionId = $baseMetadata.publisherId + "." + $baseMetadata.offerId
        $global:baseMainTemplate.variables | Add-Member -NotePropertyName "solutionId" -NotePropertyValue "$global:solutionId"
        $global:baseMainTemplate.variables | Add-Member -NotePropertyName "_solutionId" -NotePropertyValue "[variables('solutionId')]"
        
        # VERIFY IF IT IS A CONTENTSPEC OR CONTENTPACKAGE RESOURCE TYPE BY VERIFYING VERSION FROM  DATA FILE
        $contentResourceDetails = returnContentResources($contentToImport.Version)
        if ($null -eq $contentResourceDetails) {
            Write-Host "Not able to identify content resource details based on Version. Please verify if Version in data input file is correct!"
            exit 1;
        }

        $dcWithoutSpace = ($baseFolderPath + $solutionName + "/DataConnectors/").Replace("//", "/")
        $hasDCWithoutSpace = Test-Path -Path $dcWithoutSpace

        if ($hasDCWithoutSpace) {
            $DCFolderName = "DataConnectors"
        }

        if ($isCCPConnector -eq $false) {
            $DCFolderName = "Data Connectors"
            
            $ccpDict = Get-CCP-Dict -dataFileMetadata $contentToImport -baseFolderPath $solutionBasePath -solutionName $solutionName -DCFolderName $DCFolderName

            if ($null -ne $ccpDict -and $ccpDict.count -gt 0) {
                $isCCPConnector = $true
                [array]$ccpTablesFilePaths = GetCCPTableFilePaths -existingCCPDict $ccpDict -baseFolderPath $solutionBasePath -solutionName $solutionName -DCFolderName $DCFolderName
            }
        }
        Write-Host "isCCPConnector $isCCPConnector"
        $ccpConnectorCodeExecutionCounter = 1;
        foreach ($objectProperties in $contentToImport.PsObject.Properties) {
            if ($objectProperties.Name.ToLower() -in @('xdr detections', 'custom detections')) {
                continue
            }
            if ($objectProperties.Value -is [System.Array] -and $objectProperties.Name.ToLower() -ne 'dependentdomainsolutionids' -and $objectProperties.Name.ToLower() -ne 'staticdataconnectorids') {
                foreach ($file in $objectProperties.Value) {
                    $resolvedContent = Resolve-SolutionContentPath `
                        -SolutionRoot $solutionFolderBasePath `
                        -SolutionName $solutionName `
                        -ContentPath ([string]$file) `
                        -RequireFile
                    $file = $resolvedContent.RelativePath
                    $finalPath = $resolvedContent.FullPath
                    $rawData = $null
                    try {
                        $rawData = Get-Content -LiteralPath $finalPath -Raw -ErrorAction Stop
                    }
                    catch {
                        throw "Failed to read contained solution content $finalPath`: $($_.Exception.Message)"
                    }

                    try {
                        $json = ConvertFrom-Json $rawData -ErrorAction Stop; # Determine whether content is JSON or YAML
                        $validJson = $true;
                    }
                    catch {
                        $validJson = $false;
                    }
                    
                    if ($validJson) {
                        # If valid JSON, must be Workbook or Playbook
                        $objectKeyLowercase = $objectProperties.Name.ToLower()
                        if ($objectKeyLowercase -eq "workbooks") {
                            GetWorkbookDataMetadata -file $file -isPipelineRun $isPipelineRun -contentResourceDetails $contentResourceDetails -baseFolderPath $repositoryBasePath -contentToImport $contentToImport
                        }
                        elseif ($objectKeyLowercase -eq "playbooks") {
                            GetPlaybookDataMetadata -file $file -contentToImport $contentToImport -contentResourceDetails $contentResourceDetails -json $json -isPipelineRun $isPipelineRun
                        }
                        elseif ($objectKeyLowercase -eq "data connectors" -or $objectKeyLowercase -eq "dataconnectors") {
                            if ($ccpDict.Count -gt 0) {
                                $isCCPConnectorFile = $false;
                                foreach ($item in $ccpDict) {
                                    if ($item.DCDefinitionFullPath.Replace('\', '/') -eq $finalPath.Replace('\', '/')) {
                                        $isCCPConnectorFile = $true
                                        break;
                                    }
                                }

                                if ($isCCPConnectorFile -and $ccpConnectorCodeExecutionCounter -eq 1) {
                                    # current file is a ccp connector
                                    GetDataConnectorMetadata -file $file -contentResourceDetails $contentResourceDetails -dataFileMetadata $contentToImport -solutionFileMetadata $baseMetadata -dcFolderName $DCFolderName -ccpDict $ccpDict -solutionBasePath $basePath -solutionName $solutionName -ccpTables $ccpTablesFilePaths -ccpTablesCounter $ccpTablesCounter

                                    $ccpConnectorCodeExecutionCounter += 1
                                } 
                                elseif ($isCCPConnectorFile -and $ccpConnectorCodeExecutionCounter -gt 1) {
                                    continue;
                                }
                                else {
                                    # current file is a normal connector
                                    GetDataConnectorMetadata -file $file -contentResourceDetails $contentResourceDetails -dataFileMetadata $contentToImport -solutionFileMetadata $baseMetadata -dcFolderName $DCFolderName -ccpDict $null -solutionBasePath $basePath -solutionName $solutionName -ccpTables $null -ccpTablesCounter $ccpTablesCounter
                                }
                            }
                            else {
                                # current file is a normal connector
                                GetDataConnectorMetadata -file $file -contentResourceDetails $contentResourceDetails -dataFileMetadata $contentToImport -solutionFileMetadata $baseMetadata -dcFolderName $DCFolderName -ccpDict $null -solutionBasePath $basePath -solutionName $solutionName -ccpTables $null -ccpTablesCounter $ccpTablesCounter 
                            }
                        }
                        elseif ($objectKeyLowercase -eq "savedsearches") {
                            GenerateSavedSearches -json $json -contentResourceDetails $contentResourceDetails
                        }
                        elseif ($objectKeyLowercase -eq "watchlists") {
                            $watchListFileName = Get-ChildItem $finalPath

                            GenerateWatchList -json $json -isPipelineRun $isPipelineRun -watchListFileName $watchListFileName.BaseName
                        }
                        elseif ($objectKeyLowercase -eq "parsers") {
                            GenerateParsersList -file $file -contentToImport $contentToImport -contentResourceDetails $contentResourceDetails
                        }
                    }
                    else {
                        if ($file -match "(\.yaml)$" -and $objectProperties.Name.ToLower() -ne "parsers") {
                            $objectKeyLowercase = $objectProperties.Name.ToLower()
                            if ($objectKeyLowercase -eq "hunting queries") {
                                GetHuntingDataMetadata -file $file -rawData $rawData -contentResourceDetails $contentResourceDetails
                            }
                            elseif ($objectKeyLowercase -eq "summary rules" -or $objectKeyLowercase -eq "summaryrules") {
                                $summaryRuleFilePath = Join-Path $toolkitRoot "Tools/Create-Azure-Sentinel-Solution/common/summaryRules.ps1"
                                . $summaryRuleFilePath
                                GenerateSummaryRules -solutionName $solutionName -file $file -rawData $rawData -contentResourceDetails $contentResourceDetails
                            }
                            else {
                                GenerateAlertRule -file $file -contentResourceDetails $contentResourceDetails
                            }
                        }
                        else {
                            GenerateParsersList -file $file -contentToImport $contentToImport -contentResourceDetails $contentResourceDetails
                        }
                    }
                }
            }
            elseif ($objectProperties.Name.ToLower() -eq "metadata") {
                $finalPath = $metadataPath
                $rawData = Get-Content -LiteralPath $finalPath -Raw -ErrorAction Stop
                try {
                    $json = ConvertFrom-Json $rawData -ErrorAction Stop
                    $validJson = $true
                }
                catch {
                    $validJson = $false
                }
                if ($validJson -and $json) {
                    PrepareSolutionMetadata -solutionMetadataRawContent $json -contentResourceDetails $contentResourceDetails -defaultPackageVersion $defaultPackageVersion
                }
                else {
                    throw "Failed to load contained solution metadata $finalPath as JSON."
                }
            }
        }

        $global:analyticRuleCounter -= 1
        $global:workbookCounter -= 1
        $global:playbookCounter -= 1
        $global:connectorCounter -= 1
        $global:parserCounter -= 1
        $global:huntingQueryCounter -= 1
        $global:watchlistCounter -= 1
        $global:summaryRuleCounter -= 1

        updateDescriptionCount $global:connectorCounter                                "**Data Connectors:** "                     "{{DataConnectorCount}}"            $(checkResourceCounts $global:parserCounter, $global:analyticRuleCounter, $global:workbookCounter, $global:playbookCounter, $global:huntingQueryCounter, $global:watchlistCounter, $global:summaryRuleCounter)
        updateDescriptionCount $global:parserCounter                                   "**Parsers:** "                             "{{ParserCount}}"                   $(checkResourceCounts $global:analyticRuleCounter, $global:workbookCounter, $global:playbookCounter, $global:huntingQueryCounter, $global:watchlistCounter, $global:summaryRuleCounter)
        updateDescriptionCount $global:workbookCounter                                 "**Workbooks:** "                           "{{WorkbookCount}}"                 $(checkResourceCounts $global:analyticRuleCounter, $global:playbookCounter, $global:huntingQueryCounter, $global:watchlistCounter, $global:summaryRuleCounter)
        updateDescriptionCount $global:analyticRuleCounter                             "**Analytic Rules:** "                      "{{AnalyticRuleCount}}"             $(checkResourceCounts $global:playbookCounter, $global:huntingQueryCounter, $global:watchlistCounter, $global:summaryRuleCounter)
        updateDescriptionCount $global:huntingQueryCounter                             "**Hunting Queries:** "                     "{{HuntingQueryCount}}"             $(checkResourceCounts $global:playbookCounter, $global:watchlistCounter, $global:summaryRuleCounter)

        updateDescriptionCount $global:watchlistCounter                                "**Watchlists:** "                          "{{WatchlistCount}}"                $(checkResourceCounts $global:playbookCounter, $global:summaryRuleCounter)
        
        updateDescriptionCount $global:summaryRuleCounter                           "**Summary Rules:** "                       "{{SummaryRuleCount}}"             $(checkResourceCounts @($global:playbookCounter))

        updateDescriptionCount $global:customConnectorsList.Count                      "**Custom Azure Logic Apps Connectors:** "  "{{LogicAppCustomConnectorCount}}"  $(checkResourceCounts @($global:playbookCounter))
        updateDescriptionCount $global:functionAppList.Count                           "**Function Apps:** "                       "{{FunctionAppsCount}}"             $(checkResourceCounts @($global:playbookCounter))
        updateDescriptionCount ($global:playbookCounter - $global:customConnectorsList.Count - $global:functionAppList.Count)  "**Playbooks:** "   "{{PlaybookCount}}"       $false

        GeneratePackage -solutionName $solutionName -contentToImport $contentToImport -calculatedBuildPipelinePackageVersion $contentToImport.Version -IncludeXdrDetections $IncludeXdrDetections -SolutionMetadataPath (Join-Path $solutionFolderBasePath 'SolutionMetadata.json') -SkipAttributionLookup:$SkipAttributionLookup;
        if ($EnforceV31Versions -and $VersionMode -eq 'local' -and ($VersionBump -ne 'none' -or -not [string]::IsNullOrWhiteSpace($TargetVersion))) {
            Save-V31LocalPackageVersion -DataFilePath $inputFile.FullName -Version $contentToImport.Version
        }

        # check if mainTemplate and createUiDefinition json files are valid or not
        CheckJsonIsValid($solutionFolderBasePath)

        if ($ArmValidationMethod -eq "arm-ttk") {
            RunArmTtkOnPackage -solutionName $solutionName -isPipelineRun $false;
        }
        else {
            Write-Host "ARM-VALIDATION: Method=lab-deployment Status=pending CandidateGenerated=true Accepted=false"
        }
    }
}
catch {
    if ($IncludeXdrDetections) {
        throw
    }
    Write-Host "Error occurred in $EntryPointName local package creation. Error details are $_" -ForegroundColor Red
    exit 1
}