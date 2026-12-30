import { createServer } from "node:http";
import { Octokit } from "@octokit/rest";
import { expect } from "chai";

type GetPullRequestFiles = typeof import("../../utils/gitHubWrapper.js").GetPullRequestFiles;

let getPullRequestFiles: GetPullRequestFiles;

before(async () => {
  process.env.REPO_OWNER ??= "Azure";
  process.env.REPO_NAME ??= "Azure-Sentinel";
  process.env.SYSTEM_PULLREQUEST_ISFORK = "true";
  ({ GetPullRequestFiles: getPullRequestFiles } = await import("../../utils/gitHubWrapper.js"));
});

describe("GetPullRequestFiles", () => {
  it("collects files across API pages", async () => {
    const requestedPages: number[] = [];
    const server = createServer((request, response) => {
      const requestUrl = new URL(request.url ?? "/", `http://${request.headers.host ?? "localhost"}`);
      requestedPages.push(Number(requestUrl.searchParams.get("page") ?? "1"));

      const files = requestUrl.searchParams.get("page") === "2"
        ? [{ filename: "second.yaml", status: "modified" }]
        : [{ filename: "first.yaml", status: "modified" }];
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (requestUrl.searchParams.get("page") !== "2") {
        headers.Link = `<http://${request.headers.host}/repos/Azure/Azure-Sentinel/pulls/42/files?per_page=100&page=2>; rel="next"`;
      }

      response.writeHead(200, headers);
      response.end(JSON.stringify(files));
    });

    await new Promise<void>((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });

    try {
      const address = server.address();
      if (!address || typeof address === "string") {
        throw new Error("Could not determine test server port.");
      }
      const client = new Octokit({ baseUrl: `http://127.0.0.1:${address.port}` });
      const files = await getPullRequestFiles(client, "Azure", "Azure-Sentinel", 42);

      expect(requestedPages).to.deep.equal([1, 2]);
      expect(files.map(file => file.filename)).to.deep.equal(["first.yaml", "second.yaml"]);
    } finally {
      await new Promise<void>((resolve, reject) => {
        server.close(error => error ? reject(error) : resolve());
      });
    }
  });
});
