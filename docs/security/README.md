# Security information

This repo shows security information in three places:

1. **On every pull request.** CodeRabbit reports security findings with a severity, a CWE identifier and a concrete fix. Vulnerable dependencies are reported with their CVE, OSV or GHSA identifier and the fixed version. The wording is set by `reviews.security_risk_instructions` in [`.coderabbit.yaml`](../../.coderabbit.yaml).
2. **In scanners that run on each pull request:** Gitleaks (secrets), Semgrep (SAST), OSV-Scanner and Trivy (dependency CVEs), Ruff, ShellCheck, actionlint and zizmor (workflow security), dotenv-linter, Cppcheck and PHPStan.
3. **In this folder.** [`cwe-register.md`](cwe-register.md) maps each CWE to the part of this repo it matters for and to the rule that guards it. The system-level view is in [`SECURITY_MODEL.md`](../../SECURITY_MODEL.md).

Worked example: PR "Add review demo" under [`examples/review-demo/`](../../examples/review-demo/) contains one finding per class below. It is never merged.
