import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect } from "chai";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const contentValidatorPath = path.join(repoRoot, ".script/contentValidator.js");

describe("changed files validation", () => {
  it("fails when pull request files cannot be determined", () => {
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      REPO_OWNER: "Azure",
      REPO_NAME: "Azure-Sentinel",
      PRNUM: "1",
    };
    delete env.GITHUBAPPID;
    delete env.GITHUBAPPPRIVATEKEY;
    delete env.GITHUBAPPINSTALLATIONID;
    delete env.SYSTEM_PULLREQUEST_ISFORK;

    const result = spawnSync(process.execPath, [contentValidatorPath], {
      cwd: repoRoot,
      env,
      encoding: "utf8",
    });

    expect(result.signal).to.equal(null);
    expect(result.status).to.not.equal(0);
    expect(`${result.stdout}\n${result.stderr}`).to.contain(
      "Unable to determine changed pull request files",
    );
  });
});
