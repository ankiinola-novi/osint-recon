# Legal / stability note

Scraped sources are unstable and may break without notice. Any provider marked `experimental: true` (e.g. `truecaller_scrape` in Milestone 2) scrapes public HTML, is disabled by default, caches aggressively, and reports `unavailable` on failure. Do not rely on scraped fields as authoritative.

Milestone 1 ships only `libphonenumber_local`, which is fully offline and uses bundled Apache-2.0 metadata — no HTTP requests, no scraping, no third-party terms beyond the library license.

This is a recon tool, not a people-search product. Owner names are never fabricated; absence of data is reported as absence.
