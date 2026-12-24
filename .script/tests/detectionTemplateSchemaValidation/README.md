# Detection schema tests

Sentinel theories use repository-relative paths and retain the existing Analytics
Rule model, connector, kind, and whitelist validations. Standalone files under
`Detections/Custom Detections/` are tested separately against the unchanged
`Tools/SentinelToXDRMigration/schema/xdr-detection.schema.json` (Draft 2020-12).
They are not covered by Sentinel whitelists or Sentinel duplicate-ID checks.
Solution XDR copies are not standalone inputs, and matching basenames do not
cause unrelated files to be validated.

Only the legacy global duplicate-ID check retains Sentinel Detections-first
basename lookup. A matching legacy detection is read instead of the solution
rule; otherwise the unique matching solution rule is read. Standalone XDR files
are never lookup candidates. This preserves the previous baseline and its
existing whitelist, but does not prove exact-file repository-wide ID uniqueness:
solution IDs can be hidden by a legacy detection with the same basename.
Per-file Sentinel validation and XDR validation remain exact-path based.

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
