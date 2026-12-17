# Market-data source and licensing register

No external market-data provider is enabled by default. A public API, GitHub client, or downloadable dataset is not automatically licensed for unrestricted collection, storage, derived use, or redistribution.

Before enabling a provider, record and review:

| Field | Required evidence |
|---|---|
| Provider and product | Exact legal/provider name and dataset/API product |
| Terms and license | Current terms URL, license name, and review date |
| Access method | Official API, SDK, licensed export, or other documented method |
| Permitted use | Personal research, commercial use, automated access, retention limits |
| Redistribution | Whether raw data, derived data, screenshots, or reports may be shared |
| Coverage and limits | Exchanges, instruments, history, adjustment rules, rate limits |
| Point-in-time fields | Publication/availability timestamps and revision behavior |
| Operational controls | Credentials location, request throttling, retries, and deletion process |
| Approval | Explicit owner approval and date before enabling the adapter |

## Provider enablement policy

1. Keep credentials outside source control and outside model prompts.
2. Do not scrape websites or bypass access controls, rate limits, or authentication.
3. Do not infer redistribution rights from a repository's open-source license.
4. Preserve source name, source-as-of timestamp, ingestion timestamp, and batch ID.
5. If terms are unclear or point-in-time semantics are insufficient, keep the provider disabled.
6. Validate a small sample and its license before any historical bulk download.

The MarketDataProvider protocol is an integration contract only. It does not activate or endorse any provider.
