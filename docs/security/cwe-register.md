# CWE register

| CWE | Weakness | Where it matters here | Guard |
|---|---|---|---|
| [CWE-79](https://cwe.mitre.org/data/definitions/79.html) | Cross-site scripting | `command_centre/static`, `octopus_energy/dashboard.js` | `textContent`, strict CSP |
| [CWE-89](https://cwe.mitre.org/data/definitions/89.html) | SQL injection | every SQLite module | Parameterised queries (`docs/coding-guidelines.md`) |
| [CWE-94](https://cwe.mitre.org/data/definitions/94.html) | Code injection | `.github/workflows` | No `${{ github.event.* }}` in `run:`; actionlint, zizmor |
| [CWE-22](https://cwe.mitre.org/data/definitions/22.html) | Path traversal | `octopus_energy/refresh.php`, uploads | Whitelist, ID-only flag files |
| [CWE-78](https://cwe.mitre.org/data/definitions/78.html) | OS command injection | `deploy/`, `scripts/` | Regex-validated arguments, no `shell=True` |
| [CWE-208](https://cwe.mitre.org/data/definitions/208.html) | Timing side channel | token and passphrase checks | `hmac.compare_digest` |
| [CWE-352](https://cwe.mitre.org/data/definitions/352.html) | CSRF | Command Centre POST routes | CSRF token, exact Origin, `Sec-Fetch-Site` |
| [CWE-401](https://cwe.mitre.org/data/definitions/401.html) | Memory leak | any C/C++ code | Cppcheck; free on every exit path |
| [CWE-502](https://cwe.mitre.org/data/definitions/502.html) | Unsafe deserialisation | YAML/pickle loading | `yaml.safe_load` only |
| [CWE-532](https://cwe.mitre.org/data/definitions/532.html) | Secrets in logs | all modules | Never log tokens or descriptions |
| [CWE-798](https://cwe.mitre.org/data/definitions/798.html) | Hard-coded credentials | `.env*`, config | `.env` git-ignored; Gitleaks; "No hard-coded secrets" check |
| [CWE-918](https://cwe.mitre.org/data/definitions/918.html) | SSRF | `instagram_agent` media fetches | URL allow-list |
| [CWE-1427](https://cwe.mitre.org/data/definitions/1427.html) | Prompt injection | `daily_briefing`, Jarvis | Notion/Calendar content is data, not instructions |

## Dependency CVEs

No known-vulnerable pinned dependency is accepted on `main`. OSV-Scanner and Trivy flag them in the pull request. Demo only (never merged): `examples/review-demo/requirements.txt` pins `PyYAML==5.3.1`, which is affected by [CVE-2020-14343](https://nvd.nist.gov/vuln/detail/CVE-2020-14343) (arbitrary code execution through `full_load`; fixed in 5.4).
