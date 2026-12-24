using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Octokit;

namespace Kqlvalidations.Tests
{
    public abstract class YamlFilesLoader
    {
        protected const int TestFolderDepth = 6;

        private readonly string _basePath;

        protected YamlFilesLoader(string basePath = null)
        {
            _basePath = basePath;
        }

        protected string BasePath => _basePath ?? Utils.GetTestDirectory(TestFolderDepth);

        protected abstract List<string> GetDirectoryPaths();

        protected virtual bool ShouldIncludeFile(string filePath) => true;

        //declare load all files on optional parameter loadAllFiles

        public List<string> GetFilesNames(bool loadAllFiles = false)
        {
            if (loadAllFiles)
            {
                // Load all files without PR filter
                return GetAllFiles();
            }

            var gitHubApiClient = GitHubApiClient.Create();
            int prNumber = gitHubApiClient.GetPullRequestNumber();

            if (prNumber == 0)
            {
                Console.WriteLine("PR Number is not set. Running all tests");
                return GetAllFiles();
            }

            try
            {
                var prFiles = gitHubApiClient.GetPullRequestFiles();

                if (prFiles != null && prFiles.Count > 0)
                {
                    return GetValidFiles(prFiles);
                }
            }
            catch (Exception ex)
            {
                // Console.WriteLine the exception
                Console.WriteLine($"Error occurred: {ex.Message}. Stack trace: {ex.StackTrace}");
            }

            // If there are issues with PR files, return all files
            return GetAllFiles();
        }

        internal List<string> GetAllFiles()
        {
            return GetDirectoryPaths()
                .SelectMany(directoryPath => Directory.GetFiles(directoryPath, "*.yaml", SearchOption.AllDirectories))
                .Where(file => !Utils.IsPrivateSolutionContentPath(file))
                .Where(ShouldIncludeFile)
                .ToList();
        }

        internal List<string> GetValidFiles(IReadOnlyList<PullRequestFile> prFiles)
        {
            var basePath = BasePath;
            var prFilesListModified = prFiles.Select(file => Path.Combine(basePath, file.FileName.Replace('/', Path.DirectorySeparatorChar))).ToList();

            var validFiles = GetDirectoryPaths()
                .SelectMany(directoryPath => Directory.GetFiles(directoryPath, "*.yaml", SearchOption.AllDirectories))
                .Where(file => !Utils.IsPrivateSolutionContentPath(file))
                .Where(ShouldIncludeFile)
                .Where(file => prFilesListModified.Any(prFile => string.Equals(file, prFile, StringComparison.OrdinalIgnoreCase)))
                .ToList();

            if (validFiles.Count == 0)
            {
                validFiles.Add("NoFile.yaml");
            }

            return validFiles;
        }
    }
}