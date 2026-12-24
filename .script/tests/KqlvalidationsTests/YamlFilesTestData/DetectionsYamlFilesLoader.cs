using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace Kqlvalidations.Tests
{
    public class DetectionsYamlFilesLoader : YamlFilesLoader
    {
        public DetectionsYamlFilesLoader()
        {
        }

        internal DetectionsYamlFilesLoader(string basePath) : base(basePath)
        {
        }

        protected override bool ShouldIncludeFile(string filePath) =>
            !XdrDetectionsYamlFilesLoader.IsStandaloneXdrDetection(BasePath, filePath);

        protected override List<string> GetDirectoryPaths()
        {
            var basePath = BasePath;
            var detectionsDir = new List<string> { Path.Combine(basePath, "Detections")};
            var solutionDirectories = Path.Combine(basePath, "Solutions");
            var analyticsRulesDir  = Directory.GetDirectories(solutionDirectories, "Analytic Rules", SearchOption.AllDirectories);

            return analyticsRulesDir.Concat(detectionsDir).ToList();
        }
    }
}