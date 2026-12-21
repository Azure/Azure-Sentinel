# SAP BTP trusted email domains

Install the `SAPBTPTrustedDomains` watchlist and replace its placeholder with
the organization's trusted email domains, one domain per row in the `Domain`
column. Use domain names such as `example.com`, not email addresses or
wildcards. Use ASCII or punycode domains. Matching is case-insensitive and
exact: add subdomains separately. Keep the watchlist alias
`SAPBTPTrustedDomains` so the rule can find it.

The successful login from an untrusted domain rule produces no alerts until
at least one valid domain is present. A missing or empty watchlist can also
produce no results. Verify the watchlist exists, contains the intended domains,
and is available to the rule before relying on it.
