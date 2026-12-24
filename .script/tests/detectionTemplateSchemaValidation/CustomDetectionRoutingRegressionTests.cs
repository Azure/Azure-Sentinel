using System;
using System.IO;
using System.Linq;
using Xunit;

namespace Kqlvalidations.Tests
{
    public class CustomDetectionRoutingRegressionTests
    {
        private const string ValidCustomDetection = @"
schemaVersion: 1.0.0
version: 3.1.0
kind: CustomDetection
resourceType: Microsoft.Security/detectionRules
apiVersion: 2026-06-01-preview
contentProvenance:
  requiredWorkloads: []
  requiredDataConnectors: []
  dependencyReviewRequired: false
properties:
  id: xdr-c63ae777-d5e0-4113-8c9a-c2c9d3d09fcd
  displayName: Test detection
  status: disabled
  queryCondition:
    queryText: DeviceProcessEvents
  schedule:
    frequency: PT1H
  detectionAction:
    alertTemplate:
      severity: low
      entityMappings:
        hosts:
        - deviceId: DeviceId
";

        [Fact]
        public void ValidCustomDetectionUsesCanonicalSchemaWithoutSentinelFields()
        {
            Assert.True(CustomDetectionSchemaValidationTests.ValidateYaml(ValidCustomDetection).IsValid);
        }

        [Theory]
        [InlineData("kind: CustomDetection", "kind: Scheduled")]
        [InlineData("version: 3.1.0", "version: 1.0.0")]
        [InlineData("status: disabled", "status: enabled")]
        [InlineData("severity: low", "severity: critical")]
        [InlineData("queryText: DeviceProcessEvents", "queryText: ''")]
        [InlineData("frequency: PT1H", "period: PT1H")]
        [InlineData("dependencyReviewRequired: false", "dependencyReviewRequired: 'false'")]
        [InlineData("apiVersion: 2026-06-01-preview", "apiVersion: 123")]
        [InlineData("xdr-c63ae777-d5e0-4113-8c9a-c2c9d3d09fcd", "not-a-guid")]
        [InlineData("hosts:", "files:")]
        [InlineData("requiredWorkloads: []", "requiredWorkloads: [{workload: invalid, dataTypes: []}]")]
        [InlineData("requiredWorkloads: []", "requiredWorkloads: [{workload: mde, dataTypes: [], unknown: true}]")]
        [InlineData("requiredDataConnectors: []", "requiredDataConnectors: [{connectorId: test}]")]
        public void MalformedCustomDetectionFailsCanonicalSchema(string original, string replacement)
        {
            Assert.False(CustomDetectionSchemaValidationTests.ValidateYaml(
                ValidCustomDetection.Replace(original, replacement)).IsValid);
        }

        [Fact]
        public void SourceProvenanceActivatesCanonicalConditionalRequirements()
        {
            var yaml = ValidCustomDetection.Replace("  dependencyReviewRequired: false",
                "  source:\n    platform: Microsoft Sentinel\n    kind: AnalyticsRule");
            Assert.False(CustomDetectionSchemaValidationTests.ValidateYaml(yaml).IsValid);
        }

        [Theory]
        [InlineData("kind: CustomDetection\nkind: CustomDetection")]
        [InlineData("kind: [")]
        public void MalformedYamlIsNotSilentlyAccepted(string replacement)
        {
            Assert.ThrowsAny<Exception>(() => CustomDetectionSchemaValidationTests.ValidateYaml(
                ValidCustomDetection.Replace("kind: CustomDetection", replacement)));
        }

        [Fact]
        public void DiscoveryKeepsStandaloneCustomDetectionsOutOfSentinelTests()
        {
            var root = DetectionsYamlFilesTestData.GetRootPath();
            var sentinelPaths = new DetectionsYamlFilesTestData().Select(row => (string)row[0]).ToArray();
            var customPaths = new CustomDetectionsYamlFilesTestData().Select(row => (string)row[0]).ToArray();
            Assert.DoesNotContain(sentinelPaths, path => path != "NoFile.yaml"
                && DetectionsYamlFilesTestData.IsStandaloneCustomDetection(root, Path.Join(root, path)));
            Assert.All(customPaths.Where(path => path != "NoFile.yaml"), path =>
                Assert.True(DetectionsYamlFilesTestData.IsStandaloneCustomDetection(root, Path.Join(root, path))));
            Assert.Empty(sentinelPaths.Intersect(customPaths).Where(path => path != "NoFile.yaml"));
        }

        [Theory]
        [InlineData(".gitkeep")]
        [InlineData("detection.yml")]
        public void StandaloneNonYamlFilesFailTheExtensionGuard(string filename)
        {
            var standalonePath = Path.Join("Detections", "Custom Detections", "Test", filename);
            var allFiles = new[] { Path.Join("Detections", "README.md"), standalonePath };
            Assert.ThrowsAny<Exception>(() => DetectionTemplateSchemaValidationTests.AssertAllFilesAreYamls(
                allFiles, Array.Empty<string>()));
        }

        [Fact]
        public void StandaloneYamlFilesParticipateInTheExtensionGuard()
        {
            var standalonePath = Path.Join("Detections", "Custom Detections", "Test", "detection.yaml");
            DetectionTemplateSchemaValidationTests.AssertAllFilesAreYamls(
                new[] { Path.Join("Detections", "README.md"), standalonePath },
                new[] { standalonePath });
        }

        [Theory]
        [InlineData("AquaBlizzardAVHits.yaml")]
        [InlineData("AdFind_Usage.yaml")]
        public void PublishedBasenameCollisionsResolveOnlyTheSelectedPath(string basename)
        {
            var root = DetectionsYamlFilesTestData.GetRootPath();
            // Regression fixtures must be exercised even when PRNUM selects only changed implementation files.
            var sentinelPaths = Directory.GetFiles(Path.Join(root, "Solutions"), basename, SearchOption.AllDirectories)
                .Where(path => path.Contains("Analytic Rules")
                    && !DetectionsYamlFilesTestData.IsPrivateSolutionContentPath(path))
                .Select(path => Path.GetRelativePath(root, path)).ToArray();
            var customPaths = Directory.GetFiles(Path.Join(root, "Detections", "Custom Detections"),
                    basename, SearchOption.AllDirectories)
                .Select(path => Path.GetRelativePath(root, path)).ToArray();
            Assert.NotEmpty(sentinelPaths);
            Assert.Single(customPaths);
            Assert.All(sentinelPaths, path => Assert.False(Path.GetFileName(path) == path));
            var sentinelTests = new DetectionTemplateSchemaValidationTests();
            foreach (var path in sentinelPaths)
            {
                sentinelTests.Validate_DetectionTemplates_HasValidTemplateStructure(path);
                sentinelTests.Validate_DetectionTemplates_RuleKindsAreValid(path);
                sentinelTests.Validate_DetectionTemplates_HasValidConnectorIds(path);
            }
            new CustomDetectionSchemaValidationTests()
                .Validate_CustomDetections_HasValidTemplateStructure(customPaths.Single());
        }

        [Fact]
        public void LegacyDetectionPrecedenceIsLimitedToTheGlobalIdCheck()
        {
            var root = DetectionsYamlFilesTestData.GetRootPath();
            var fixtureRoot = Path.Join(root, ".script", "tests", "detectionTemplateSchemaValidation",
                ".routing-regression-" + Guid.NewGuid().ToString("N"));
            var legacyPath = Path.Join(fixtureRoot, "Detections", "Legacy", "Collision.yaml");
            var solutionPath = Path.Join(fixtureRoot, "Solutions", "Example", "Analytic Rules", "Collision.yaml");
            var customPath = Path.Join(fixtureRoot, "Detections", "Custom Detections", "Collision.yaml");
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(legacyPath));
                Directory.CreateDirectory(Path.GetDirectoryName(solutionPath));
                Directory.CreateDirectory(Path.GetDirectoryName(customPath));
                File.WriteAllText(legacyPath, "kind: Scheduled\n");
                File.WriteAllText(solutionPath, "kind: CustomDetection\n");
                File.WriteAllText(customPath, ValidCustomDetection);

                Assert.Equal(legacyPath, DetectionTemplateSchemaValidationTests.ResolveLegacyGlobalIdCheckPath(
                    fixtureRoot, solutionPath, new[] { legacyPath, solutionPath, customPath }));
                var sentinelTests = new DetectionTemplateSchemaValidationTests();
                sentinelTests.Validate_DetectionTemplates_RuleKindsAreValid(Path.GetRelativePath(root, legacyPath));
                Assert.ThrowsAny<Exception>(() => sentinelTests.Validate_DetectionTemplates_RuleKindsAreValid(
                    Path.GetRelativePath(root, solutionPath)));
                Assert.True(CustomDetectionSchemaValidationTests.ValidateYaml(File.ReadAllText(customPath)).IsValid);
            }
            finally
            {
                if (Directory.Exists(fixtureRoot))
                {
                    Directory.Delete(fixtureRoot, true);
                }
            }
        }

        [Fact]
        public void LegacyGlobalLookupFallsBackToSolutionRatherThanStandaloneXdr()
        {
            var root = DetectionsYamlFilesTestData.GetRootPath();
            var solutionPath = Path.Join(root, "Solutions", "Example", "Analytic Rules", "Collision.yaml");
            var customPath = Path.Join(root, "Detections", "Custom Detections", "Collision.yaml");
            Assert.Equal(solutionPath, DetectionTemplateSchemaValidationTests.ResolveLegacyGlobalIdCheckPath(
                root, solutionPath, new[] { solutionPath, customPath }));
        }
    }
}
