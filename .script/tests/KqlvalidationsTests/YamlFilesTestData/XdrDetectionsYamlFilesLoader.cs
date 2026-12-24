using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace Kqlvalidations.Tests
{
    public class XdrDetectionsYamlFilesLoader : YamlFilesLoader
    {
        public XdrDetectionsYamlFilesLoader()
        {
        }

        internal XdrDetectionsYamlFilesLoader(string basePath) : base(basePath)
        {
        }

        internal static bool IsStandaloneXdrDetection(string basePath, string filePath)
        {
            var standaloneRoot = Path.GetFullPath(Path.Combine(basePath, "Detections", "Custom Detections"))
                + Path.DirectorySeparatorChar;
            return Path.GetFullPath(filePath).StartsWith(standaloneRoot, StringComparison.OrdinalIgnoreCase);
        }

        protected override List<string> GetDirectoryPaths()
        {
            var basePath = BasePath;
            var directories = new List<string>();
            var standaloneDir = Path.Combine(basePath, "Detections", "Custom Detections");
            if (Directory.Exists(standaloneDir))
            {
                directories.Add(standaloneDir);
            }

            var solutionsDir = Path.Join(basePath, "Solutions");
            if (!Directory.Exists(solutionsDir))
            {
                return directories;
            }

            directories.AddRange(Directory.EnumerateDirectories(solutionsDir)
                .Select(solDir => Path.Combine(solDir, "XDR Detections"))
                .Where(dir => Directory.Exists(dir) && !Utils.IsPrivateSolutionContentPath(dir))
                .ToList());
            return directories;
        }
    }
}
