# ANTI-ARTEX watchlists

These watchlists are optional and are not part of the solution install. Deploy each template you want into the resource group of your Microsoft Sentinel workspace, in incremental mode:

- `ARTEX_IOCs.json`: indicators used by ANTI-ARTEX hunt 12. Parameters: `workspace`, `deploy=true`.
- `EgressIPs.json`, `ARTEX_Decoys.json`, `ARTEX_AnalystWorkstations.json`: empty lists that you fill. Parameters: `workspace`, `deploy=true`, `confirmCreateNewOrgWatchlists=true`.

Deploy an organization list only when its alias does not exist yet: a new deployment rewrites the watchlist settings. Never deploy in Complete mode.
