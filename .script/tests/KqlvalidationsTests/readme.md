This test is validating the sintactic correctness of the detection queries.
It is using the [kusto.language](https://github.com/microsoft/Kusto-Query-Language) nuget to do so.

Standalone YAML files under `Detections/Custom Detections/` and solution files
under `Solutions/<solution>/XDR Detections/` use the XDR KQL validator, including
`properties.id` and `properties.queryCondition.queryText`. Standalone XDR files
are excluded from Sentinel detection discovery by path, not by YAML contents,
so malformed files still reach XDR validation. Other Sentinel detections retain
their top-level `id` and `query` checks. PR filtering keeps full source paths,
including standalone and solution files with the same basename.
Standalone files do not inherit the skipped-template list from their source
solutions; existing solution XDR skip checks remain unchanged.

Run the focused routing regressions from this directory:

```powershell
dotnet test .\Kqlvalidations.Tests.csproj --filter FullyQualifiedName~StandaloneXdrKqlRegressionTests
```
