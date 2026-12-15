---
name: sentinel-xdr-issue-reporter
description: Collect sanitized session context and file a public-safe GitHub issue for XDR Solution Manager or SentinelToXDRMigration bugs and blockers after explicit user review.
---

# Report a Toolkit Issue Safely

Use this skill when a user asks to create or file a GitHub issue for the XDR
Solution Manager agent or `Tools\SentinelToXDRMigration` toolkit, or wants to
report a failure or blocker to maintainers.

## Immutable toolkit boundary

Reporting an issue is strictly read-only on repository code. Never patch,
edit, or work around toolkit source files, skills, schemas, or agent
definitions as part of filing a bug report.

## Public-repo privacy rules

The target repository is public. Never include any of the following in the
issue title, body, labels, or comments:

- Emails, UPNs, Microsoft aliases, or personal names
- Tenant IDs, subscription IDs, workspace IDs, or ARM resource IDs
- Access tokens, JWTs, SAS URLs, keys, passwords, or `.env` values
- Local filesystem paths or OS usernames (`C:\Users\...`, `/Users/...`, `/home/...`)
- Internal URLs (`*.corp.microsoft.com`, `dev.azure.com/...`, internal wikis)
- Raw KQL queries with customer values, mock data payloads, or customer log rows
- Raw run IDs (`YYYYMMDDTHHMMSSZ-<hex>`) or raw local log directory paths (emitted on `stderr`)

Never rely on manual review alone—always run both the deterministic collector
and the final Markdown scanner below.

## Workflow

### 1. Collect deterministic sanitized context

Run the read-only CLI helper:

```powershell
sentinel-xdr-migration issue-context --solution "<solution-path>" --run-id "<run-id>"
```

- Omit `--solution` if no solution was selected yet (for example, a startup or
  `doctor` failure).
- Omit `--run-id` to automatically inspect the latest run for that solution.
- `issue-context` prints only public-safe JSON on stdout; if a run folder
  exists, its local path is printed on `stderr` for private chat reference
  only—never copy it into the GitHub issue body.

### 2. Merge with session understanding

Combine the CLI JSON output with concise, sanitized context from the current
conversation:

- **Summary**: 2–3 sentences stating what the user was trying to do and where
  it failed or blocked.
- **Expected vs. Actual**: What should have happened vs. what happened
  (including exit codes or agent/MCP errors).
- **Session Timeline**: 3–8 short chronological bullets covering both CLI steps
  and non-CLI events (such as Triage MCP errors, auth prompts, or approval-gate
  loops).
- **Repro & Failing Scope**:
  - Sanitized CLI command (flags only, no secrets or raw run IDs)
  - `affectedPublicFiles` from `issue-context` (repo-relative `Solutions/...`
    paths only)
  - Relative code frame (`solution_manager/...py:<line>`) if an exception
    occurred
  - Git commit SHA and dirty status (`gitDirtyToolkit`, `gitDirtySolutionCount`)
- **Workflow & Blocker Snapshot**: Stage statuses, `topBlockers`, and summary
  counts from `issue-context`.
- **Sanitized Log Excerpt**: Up to 25–30 lines from `logExcerpt` in a fenced
  code block.
- **Environment**: `toolVersion`, `pythonVersion`, `os`, `gitCommit`, and
  `doctor` check statuses (`passed`/`failed` only).
- **Redaction Note**: One line listing `redactionSummary` counts (never raw
  values).

### 3. Check for duplicate open issues

If `gh` CLI is available and authenticated, run a quick read-only search against
the target repository:

```powershell
gh issue list --repo "<owner>/<repo>" --search "<short error or stage keywords> is:open" --limit 5
```

If a closely matching open issue exists, show it to the user so they can choose
whether to comment on the existing issue (still passing through Step 4
`issue-scan`, Step 5 approval, and `--repo "<owner>/<repo>"`) or still open a
new one. If `gh` is unavailable or unauthenticated, skip this step and note it.

### 4. Mandatory PII/secret scan before preview

Write the complete drafted Markdown body to a temporary file in the system temp
directory and scan **both the title and body**:

```powershell
sentinel-xdr-migration issue-scan --title "<title>" --body-file "<temp-draft-path>"
```

- If `safe` is `false` (exit code `1`), remove or redact every flagged category
  and re-run `issue-scan` until `safe` is `true` (exit code `0`).
- Never proceed to preview or submission while `issue-scan` reports findings.

### 5. Mandatory human preview and approval

Present the complete draft in chat:

- Target repository (default: current git repository; confirm with the user)
- Exact issue title and labels (for example: `bug`)
- Complete Markdown body
- Redaction counts from `issue-context` and confirmation that `issue-scan`
  passed with 0 findings

Immediately before asking for user approval, paste this exact notice in chat:

> Privacy & Security Check: Please review the full title and body above before submitting to verify that no secrets, tokens, tenant/workspace IDs, customer data, or PII will be exposed in this public repository.

Then ask the user for explicit approval to:
1. **Create GitHub issue**
2. **Edit draft** (apply the requested changes, re-run Step 4 `issue-scan` until `safe` is `true`, re-display the updated draft and Privacy & Security Check notice, and re-confirm before submission)
3. **Save locally only (do not submit)**

Never run `gh issue create` without explicit user approval.

### 6. Submit (or fallback) and share local logs path in chat only

- **If approved and `gh` is authenticated**:
  ```powershell
  gh issue create --repo "<owner>/<repo>" --title "<title>" --body-file "<temp-draft-path>" --label "bug"
  ```
  Always pass `--repo "<owner>/<repo>"` using the target repository confirmed in Step 5 so fork checkouts never open issues against the wrong repository. Print the created issue URL in your reply, then delete `<temp-draft-path>`.
- **If `gh` is unavailable or unauthenticated** (or if the user chose local
  only): save the sanitized Markdown draft locally, print its path, and provide
  a short GitHub new-issue URL (do not stuff long bodies into the URL query
  string).
- **Private logs pointer (chat only)**: If `issue-context` printed a local
  logs directory on `stderr`, share that path in chat with a reminder that it
  can be shared privately (for example, in Teams) if maintainers need deeper
  logs—and must **not** be uploaded to the public GitHub issue.
