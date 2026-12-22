# Sources

Per-provider data sources, licensing/terms, rate limits, and confidence rationale. Each provider module also carries this in its docstring.

| Provider | Data source | Terms / license | Rate limits | Confidence rationale |
| --- | --- | --- | --- | --- |
| `libphonenumber_local` | Bundled `phonenumbers>=9.0.40` offline metadata (geocoder, carrier map, timezones, number types) | Apache-2.0 (python-libphonenumber / Google libphonenumber metadata) | Unlimited (in-process, offline) | validity/possible/country_code 95; carrier 85 (offline map, can be stale); line_type 85; timezones 80; region/area 70 (coarse geocoder description) |

Providers added in later milestones must be appended here with the same four columns before being enabled.
