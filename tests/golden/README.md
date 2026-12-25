# Golden report fixtures

Regression baseline snapshotted **before** Batch A (interface/export/case/CLI/notifications)
and Batch B work began. Produced by running one phone job (`+923001234567`) and one email
job (`ayesha@example.com`) with all network providers disabled (offline, deterministic).

- `phone_plus923001234567.json` — full `GET /api/jobs/{id}/report` payload
- `email_ayesha_at_example.com.json` — full `GET /api/jobs/{id}/report` payload

Golden regression tests compare field-by-field, ignoring volatile `generated_at`,
`changed_since`, timestamps, and hashes. Do not update these files to make a failing
regression test pass; investigate the change in parser/scoring behavior first.
