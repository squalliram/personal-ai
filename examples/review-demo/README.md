# Review demo (do not merge)

Intentionally flawed code that shows what CodeRabbit reports. Every file is fake and nothing here is imported or deployed.

| File | Finding | CWE / CVE |
|---|---|---|
| `user_lookup.py` | SQL injection; hard-coded API key; key written to the log; unused import | CWE-89, CWE-798, CWE-532 |
| `.env.demo` | Committed secrets | CWE-798 |
| `requirements.txt` | Vulnerable `PyYAML==5.3.1` | CVE-2020-14343 |
| `config_loader.py` | `yaml.load` on untrusted input | CWE-502 |
| `http_client.c` | Buffer is not freed on the error path | CWE-401 |
| `storage_backend.py` | New abstract interface, reviewed as an API change | n/a |
