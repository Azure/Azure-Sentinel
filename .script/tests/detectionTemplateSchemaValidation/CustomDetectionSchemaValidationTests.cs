using Json.Schema;
using Newtonsoft.Json;
using System;
using System.IO;
using System.Text.Json.Nodes;
using Xunit;
using YamlDotNet.Serialization;

namespace Kqlvalidations.Tests
{
    public class CustomDetectionSchemaValidationTests
    {
        private static readonly Lazy<JsonSchema> Schema = new Lazy<JsonSchema>(() =>
            JsonSchema.FromFile(Path.Join(DetectionsYamlFilesTestData.GetRootPath(),
                "Tools", "SentinelToXDRMigration", "schema", "xdr-detection.schema.json")));

        [Theory]
        [ClassData(typeof(CustomDetectionsYamlFilesTestData))]
        public void Validate_CustomDetections_HasValidTemplateStructure(string relativePath)
        {
            if (relativePath == "NoFile.yaml")
            {
                return;
            }

            var yaml = File.ReadAllText(Path.Join(DetectionsYamlFilesTestData.GetRootPath(), relativePath));
            var results = ValidateYaml(yaml);
            Assert.True(results.IsValid, $"Invalid Custom Detection '{relativePath}': {System.Text.Json.JsonSerializer.Serialize(results)}");
        }

        internal static EvaluationResults ValidateYaml(string yaml)
        {
            // Preserve quoted strings, but retain native YAML booleans and numbers for schema type checks.
            var document = new DeserializerBuilder()
                .WithAttemptingUnquotedStringTypeDeserialization()
                .WithDuplicateKeyChecking()
                .Build().Deserialize<object>(yaml);
            return Schema.Value.Evaluate(JsonNode.Parse(JsonConvert.SerializeObject(document)),
                new EvaluationOptions { OutputFormat = OutputFormat.List });
        }
    }
}
