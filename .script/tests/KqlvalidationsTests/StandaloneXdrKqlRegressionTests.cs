using System;
using System.IO;
using System.Linq;
using Microsoft.Azure.Sentinel.KustoServices.Contract;
using Octokit;
using Xunit;

namespace Kqlvalidations.Tests
{
    public class StandaloneXdrKqlRegressionTests : IDisposable
    {
        private readonly string _root = Path.Combine(Utils.GetToolkitTestDirectory(3),
            ".StandaloneXdrFixtures-" + Guid.NewGuid().ToString("N"));
        private const string RuleId = "xdr-11111111-2222-3333-4444-555555555555";

        public StandaloneXdrKqlRegressionTests()
        {
            Directory.CreateDirectory(Path.Combine(_root, "Solutions"));
            Directory.CreateDirectory(Path.Combine(_root, "Detections"));
        }

        [Fact]
        public void Discovery_IsolatesStandaloneXdrWithoutInspectingYaml()
        {
            var standalone = Write("not: [valid YAML", "Detections", "Custom Detections", "Vendor", "Broken.yaml");
            var sentinel = Write("id: sentinel\nquery: print value=1", "Detections", "Vendor", "Rule.yaml");
            var similarlyNamed = Write("id: sentinel\nquery: print value=1",
                "Detections", "Custom Detections Backup", "Rule.yaml");
            var analytic = Write("id: analytic\nquery: print value=1",
                "Solutions", "Vendor", "Analytic Rules", "Rule.yaml");
            var solutionXdr = Write("properties: {}", "Solutions", "Vendor", "XDR Detections", "Rule.yaml");

            var detections = new DetectionsYamlFilesLoader(_root).GetFilesNames(true);
            Assert.Equal(3, detections.Count);
            Assert.Contains(sentinel, detections);
            Assert.Contains(similarlyNamed, detections);
            Assert.Contains(analytic, detections);
            Assert.DoesNotContain(standalone, detections);
            Assert.DoesNotContain(solutionXdr, detections);

            var xdr = new XdrDetectionsYamlFilesLoader(_root).GetFilesNames(true);
            Assert.Equal(2, xdr.Count);
            Assert.Contains(standalone, xdr);
            Assert.Contains(solutionXdr, xdr);
        }

        [Fact]
        public void Discovery_FindsStandaloneXdrWithoutSolutionXdrDirectories()
        {
            Directory.Delete(Path.Combine(_root, "Solutions"));
            var standalone = Write("properties: {}", "Detections", "Custom Detections", "Rule.yaml");
            Assert.Equal(standalone, Assert.Single(new XdrDetectionsYamlFilesLoader(_root).GetFilesNames(true)));
        }

        [Fact]
        public void PullRequestFiltering_PreservesDuplicateBasenamesAndSourcePaths()
        {
            var standalone = Write("properties: {}", "Detections", "Custom Detections", "Vendor", "Rule.yaml");
            var solution = Write("properties: {}", "Solutions", "Vendor", "XDR Detections", "Rule.yaml");
            var suffix = Write("properties: {}", "Solutions", "Vendor", "XDR Detections", "Rule.yaml.yaml");
            var loader = new XdrDetectionsYamlFilesLoader(_root);
            Assert.Equal(3, loader.GetFilesNames(true).Count);

            var standaloneChange = Change(standalone);
            var solutionChange = Change(solution);
            Assert.Equal(standalone, Assert.Single(loader.GetValidFiles(new[] { standaloneChange })));
            Assert.Equal(solution, Assert.Single(loader.GetValidFiles(new[] { solutionChange })));
            var both = loader.GetValidFiles(new[] { standaloneChange, solutionChange });
            Assert.Equal(2, both.Count);
            Assert.DoesNotContain(suffix, both);
            Assert.Equal("NoFile.yaml", Assert.Single(
                new DetectionsYamlFilesLoader(_root).GetValidFiles(new[] { standaloneChange, solutionChange })));
        }

        [Theory]
        [InlineData("Detections", "Custom Detections")]
        [InlineData("Solutions", "Vendor")]
        public void Validation_UsesNestedIdAndQueryText(string firstDirectory, string secondDirectory)
        {
            var parts = firstDirectory == "Solutions"
                ? new[] { firstDirectory, secondDirectory, "XDR Detections", "Nested.yaml" }
                : new[] { firstDirectory, secondDirectory, "Nested.yaml" };
            var path = Write($"properties:\n  id: {RuleId}\n  queryCondition:\n    queryText: 'print value=1'\n", parts);
            CreateValidator().ValidateXdrDetectionQuery(
                Path.GetFileName(path), Utils.EncodeToBase64(path), _root);
        }

        [Theory]
        [InlineData("properties:\n  id: xdr-test\n  queryCondition:\n    queryText: 'print ('", "xdr-test")]
        [InlineData("properties:\n  id: xdr-test\n  queryCondition: {}", "missing")]
        [InlineData("properties:\n  id: xdr-test\n  queryCondition:\n    queryText: ''", "missing")]
        [InlineData("properties:\n  id: xdr-test\n  queryCondition:\n    queryText: null", "missing")]
        [InlineData("properties:\n  id: xdr-test\n  queryCondition:\n    queryText: '   '", "missing")]
        [InlineData("properties:\n  id: xdr-test", "missing")]
        [InlineData("properties: {}", "missing")]
        [InlineData("properties: [", null)]
        public void Validation_RejectsMalformedStandaloneXdr(string yaml, string expectedMessage)
        {
            var path = Write(yaml, "Detections", "Custom Detections", "Invalid.yaml");
            var exception = Assert.ThrowsAny<Exception>(() =>
                CreateValidator().ValidateXdrDetectionQuery(
                    Path.GetFileName(path), Utils.EncodeToBase64(path), _root));
            if (expectedMessage != null)
            {
                Assert.Contains(expectedMessage, exception.Message);
            }
        }

        [Fact]
        public void Validation_KeepsSentinelTopLevelChecks()
        {
            var path = Write("id: sentinel-test\nquery: 'print value=1'", "Detections", "Vendor", "Sentinel.yaml");
            var validator = CreateValidator();
            validator.Validate_DetectionQueries_HaveValidKql(Path.GetFileName(path), Utils.EncodeToBase64(path));
            File.WriteAllText(path, "id: sentinel-test\nquery: 'print ('");
            Assert.ThrowsAny<Exception>(() =>
                validator.Validate_DetectionQueries_HaveValidKql(Path.GetFileName(path), Utils.EncodeToBase64(path)));
        }

        [Fact]
        public void Validation_DoesNotSkipMalformedStandaloneForSkippedSourceId()
        {
            var skippedId = TemplatesToSkipValidationReader.WhiteListTemplates
                .First(template => !string.IsNullOrWhiteSpace(template.id)
                    && !string.IsNullOrWhiteSpace(template.templateName)
                    && !string.IsNullOrWhiteSpace(template.validationFailReason)).id;
            var yaml = $"properties:\n  id: {RuleId}\n  originalRuleId: {skippedId}\n";
            var standalone = Write(yaml, "Detections", "Custom Detections", "Rule.yaml");
            var solution = Write(yaml, "Solutions", "Vendor", "XDR Detections", "Rule.yaml");
            var validator = CreateValidator();

            var exception = Assert.ThrowsAny<Exception>(() =>
                validator.ValidateXdrDetectionQuery("Rule.yaml", Utils.EncodeToBase64(standalone), _root));
            Assert.Contains("missing", exception.Message);
            validator.ValidateXdrDetectionQuery("Rule.yaml", Utils.EncodeToBase64(solution), _root);

            File.WriteAllText(standalone, yaml + "  queryCondition:\n    queryText: 'print ('");
            exception = Assert.ThrowsAny<Exception>(() =>
                validator.ValidateXdrDetectionQuery("Rule.yaml", Utils.EncodeToBase64(standalone), _root));
            Assert.Contains(RuleId, exception.Message);
        }

        [Fact]
        public void Validation_DoesNotSkipRealFileNamedLikeNoChangePlaceholder()
        {
            var path = Write("properties: {}", "Detections", "Custom Detections", "NoFile.yaml");
            var validator = CreateValidator();
            var exception = Assert.ThrowsAny<Exception>(() =>
                validator.Validate_XdrDetectionQueries_HaveValidKql("NoFile.yaml", Utils.EncodeToBase64(path)));
            Assert.Contains("missing", exception.Message);
            validator.Validate_XdrDetectionQueries_HaveValidKql("NoFile.yaml", Utils.EncodeToBase64("NoFile.yaml"));
        }

        private string Write(string yaml, params string[] parts)
        {
            var path = Path.Combine(new[] { _root }.Concat(parts).ToArray());
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path, yaml);
            return path;
        }

        private static KqlValidationTests CreateValidator() =>
            new KqlValidationTests(new KqlQueryAnalyzerBuilder().Build());

        private PullRequestFile Change(string path) => new PullRequestFile(
            null, Path.GetRelativePath(_root, path).Replace('\\', '/'), "modified",
            0, 0, 0, null, null, null, null, null);

        public void Dispose()
        {
            Directory.Delete(_root, true);
        }
    }
}
