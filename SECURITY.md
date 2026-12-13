# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security vulnerabilities. Report them privately:

- [Report a vulnerability](https://github.com/Cassiiopeia/pro-codewave/security/advisories/new)

Include the affected file, the pro-codewave version, steps to reproduce and the expected impact.

## Supported versions

Only the latest release receives security fixes.

## Scope

pro-codewave reads untrusted diffs, installs git hooks, runs external analyzers and posts to GitHub from Actions. Reports in these areas are especially welcome:

- Command or argument injection through file names, branch names or configuration
- Secrets leaking into reports, PR comments, issues or LLM requests
- GitHub Action inputs passed into shell commands
