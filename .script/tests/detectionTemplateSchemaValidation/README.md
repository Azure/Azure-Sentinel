# Detection schema tests

Sentinel theories use repository-relative paths and retain the existing Analytics
Rule model, connector, kind, and whitelist validations. Standalone files under
`Detections/Custom Detections/` are tested separately against the unchanged
`Tools/SentinelToXDRMigration/schema/xdr-detection.schema.json` (Draft 2020-12).
They are not covered by Sentinel whitelists or Sentinel duplicate-ID checks.
Solution XDR copies are not standalone inputs, and matching basenames do not
cause unrelated files to be validated.

The global `.yaml` extension count still includes the entire standalone subtree,
with the existing single root README allowance. The YamlDotNet upgrade supplies
native unquoted scalar deserialization and duplicate-key rejection for XDR
schema validation; legacy Sentinel conversion still uses its default settings.

The project still targets .NET Core 3.1 and requires its runtime to execute tests.
Restore requires access to a package feed containing JsonSchema.Net and
YamlDotNet, in addition to the existing dependencies.

Run focused regressions from this directory:

```powershell
dotnet test DetectionTemplateSchemaValidation.Tests.csproj --filter "FullyQualifiedName~CustomDetectionRoutingRegressionTests|FullyQualifiedName~CustomDetectionSchemaValidationTests"
```

For the published-basename regressions, the checkout must include the
corresponding Sentinel rules and standalone Custom Detection examples.
`SENTINEL_VALIDATION_CONTENT_ROOT` can select another complete content checkout;
that checkout must also contain the canonical XDR schema.
