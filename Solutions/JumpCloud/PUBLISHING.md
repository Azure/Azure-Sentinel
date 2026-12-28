# Publishing JumpCloud to Microsoft Sentinel Content Hub

## Status checklist

### A. Partner readiness
- [ ] Commercial Marketplace account in [Partner Center](https://partner.microsoft.com/)
- [ ] Email [AzureSentinelPartner@microsoft.com](mailto:AzureSentinelPartner@microsoft.com) that JumpCloud is preparing a CCF solution
- [x] Confirm JumpCloud `publisherId` (`jumpcloud1796124689671`) and `offerId` (`azure-sentinel-solution-jumpcloud`)

### B. Repo content (this folder)
- [x] CCF connector files (definition, poller, DCR, table)
- [x] Logo in `Azure-Sentinel/Logos/JumpCloud.svg`
- [x] Solution metadata + data input file
- [x] Release notes
- [x] Starter analytic rules + hunting queries
- [x] Connector ID registered in `ValidConnectorIds.json`
- [x] Table schema registered under KQL custom tables tests
- [x] Set `publisherId` in `SolutionMetadata.json` to `jumpcloud1796124689671`
- [ ] Generate and commit `Package/` via V3 packaging tool (see walkthrough below)

## V3 packaging walkthrough (local)

### Prerequisites
1. PowerShell 7+ (`pwsh`)
2. Node.js
3. YAML module: `Install-Module powershell-yaml -Scope CurrentUser`
4. Optional but recommended: ARM-TTK clone for validation

### 1. Confirm solution inputs
- `Solutions/JumpCloud/Data/Solution_JumpCloud.json` (content list + `BasePath`)
- `Solutions/JumpCloud/SolutionMetadata.json` (`publisherId` / `offerId`)
- CCF folder: `Data Connectors/JumpCloudDIEvents_ccf/` with `*_ConnectorDefinition`, `*_PollerConfig`, `*_DCR`, `*_Table`

### 2. Run packaging (recommended for your case)

**Important (bash/zsh):** do **not** use backticks around parameters. Backticks are command substitution in the shell.

```bash
cd /Users/amol.patil/Desktop/work/code/Azure-Sentinel

# Packaging only (recommended first) — V3.1 supports VersionBump none
pwsh ./Tools/Create-Azure-Sentinel-Solution/V3/createSolutionV3_1.ps1 \
  -SolutionDataFolderPath "./Solutions/JumpCloud/Data" \
  -VersionMode local \
  -VersionBump none
```

Then optionally validate (note: `build-and-validate.ps1` only allows VersionBump patch|minor|major):

```bash
# Package + validate (bumps patch unless you already packaged)
pwsh .script/local-validation/build-and-validate.ps1 -SolutionName "JumpCloud" -VersionBump patch

# Or validate only after Package/ exists
pwsh .script/local-validation/build-and-validate.ps1 -SolutionName "JumpCloud" -SkipPackaging
```

Hyperlink check may fail on `Logos/JumpCloud.svg` raw GitHub URL until the logo is merged to `master` — that is expected for a first PR.

Or packaging only with V3.1:

```powershell
cd /Users/amol.patil/Desktop/work/code/Azure-Sentinel

pwsh ./Tools/Create-Azure-Sentinel-Solution/V3/createSolutionV3_1.ps1 `
  -SolutionDataFolderPath "./Solutions/JumpCloud/Data" `
  -VersionMode local `
  -VersionBump none
```

Legacy Sentinel-only entry point (also fine for JumpCloud today):

```powershell
cd /Users/amol.patil/Desktop/work/code/Azure-Sentinel/Tools/Create-Azure-Sentinel-Solution/V3
pwsh ./createSolutionV3.ps1 -SolutionDataFolderPath "/Users/amol.patil/Desktop/work/code/Azure-Sentinel/Solutions/JumpCloud/Data" -VersionMode local -VersionBump none
```

### 3. Expected outputs
Under `Solutions/JumpCloud/Package/`:
- `mainTemplate.json`
- `createUiDefinition.json`
- `3.2.2.zip` (version matches `Solution_JumpCloud.json`; V3.1 requires `>= 3.2.2` and `< 4.0.0`)
- often `testParameters.json`

### 4. After packaging
1. Fix any packaging / ARM-TTK errors the script prints
2. Commit the `Package/` artifacts with the solution
3. Use that same ZIP later in Partner Center (must match GitHub `master`)

### C. GitHub PR to Azure/Azure-Sentinel
1. Fork and branch from `master`
2. Include:
   - `Solutions/JumpCloud/**`
   - `Logos/JumpCloud.svg`
   - `.script/tests/.../JumpCloudEvents_CL.json`
   - `.script/tests/.../ValidConnectorIds.json` entry
   - `Solutions/JumpCloud/Package/**` after packaging
3. Pass CI / ARM-TTK / packaging validation
4. Address Microsoft review feedback
5. Merge to `master` **before** Partner Center certification upload

### D. Partner Center offer
1. Marketplace offers → New offer → **Azure application**
2. Offer ID = `offerId` from `SolutionMetadata.json` (immutable after create)
3. Publisher ID must match `publisherId` (`jumpcloud1796124689671`)
4. Partner Center listing fields:
   - Product name: `JumpCloud Directory Insights`
   - Publisher string: `JumpCloud Inc.`
   - Support: `support@jumpcloud.com` / https://support.jumpcloud.com/
   - Docs: https://jumpcloud.com/support/siem-integration-in-directory-insights · https://docs.jumpcloud.com/api/data-export/0.1.0/index.html
4. Offer listing:
   - Branding: **Microsoft Sentinel** (never “Azure Sentinel”)
   - Search keywords must include GUID: `f1de974b-f438-4719-b423-8bf704ba2aef`
5. Plan: Solution template, Public (not hidden), Azure Global
6. Technical configuration: upload the exact `Package/3.2.2.zip` from GitHub `master`
7. Preview with test subscription IDs → certify → go live

## Official docs
- https://learn.microsoft.com/en-us/azure/sentinel/isv/develop-siem-solutions-overview
- https://learn.microsoft.com/en-us/azure/sentinel/isv/package-siem-solutions-overview
- https://learn.microsoft.com/en-us/azure/sentinel/publish-sentinel-solutions
- https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/README.md
