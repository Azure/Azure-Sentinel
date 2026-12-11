


  
  

# Filtering testing script

The purpose of the script is to validate the functionality of the parameters filtering in an ASIM parser.

  

## Prerequisites

- Python 3.7 or later.

- Azure Identity client library and Azure Monitor Query client library. These libraries can be installed with the following commands:

	```
	pip install azure-identity
	
	pip install azure-monitor-query
	```

	The script sends queries to your workspace to perform the validations. These libraries are needed in order to authenticate and perform the queries.

## Requirments

- A yaml file of an ASIM parser.

- A workspace with relevant data for the parser you need to test. Without enough data, the testing will be insufficient or impossible.

  

## Running the script

To run the test script, use the following command:

  

python ASimFilteringTest.py <workspace_id> <path_to_parser_file> <days_range_to_query_ws_over>

Arguments explanation:

1. workspace_id - ID of a workspace you have access to and has relevant data for the parser.

2. path_to_parser_file - A full or relative path to the yaml file of the parser.

3. days_range_to_query_ws_over - A number of days to query over the data in the workspace. A longer day range will lead to a longer run time of the script. On the other hand, a longer day range will provide more data which will enhance the quality of the test.

  

For example: To test the parser file `C:\parsers\vimDnsMicrosoftOMSfict.yaml` , on a workspace with id `123-456`, over the last `99` days use the command:

  

python ASimFilteringTest.py 123-456 C:\parsers\vimDnsMicrosoftOMSfict.yaml 99

  

## Results

The filtering tests support EmailEvent parsers, including recipient matching across the To, CC, and BCC arrays. If a workspace has only constant, empty, or unavailable field values, the validator reports partial coverage while still checking defaults, usable matching values when present, and absent values. Empty codes and IPs are not required positive inputs.

The shared `.script` validator tests inclusive `starttime` (`>=`) and `endtime` (`<=`) against `TimeGenerated` for AlertEvent, AuditEvent, Authentication, DhcpEvent, Dns, FileEvent, NetworkSession, ProcessEvent, RegistryEvent, UserManagement, and WebSession. EmailEvent retains `EventStartTime` and `EventEndTime`, respectively, to preserve its message/event-time contract. Test bounds and expected predicates use the same mapped clock, even when ingestion time has been rebased and payload dates are old. Null, before-first, at-first, midpoint, at-last, and after-last bounds compare timestamp/count multisets against the native predicate. Null, constant, or too-narrow timestamp ranges are explicitly partial. The production `cutofftime` contract remains strictly `< cutoff`, not inclusive.

This legacy script intentionally still skips available datetime columns and supports fewer schemas; it does not gain the shared validator's datetime or cutoff tests. Its overlapping time mappings agree with the shared catalog. Both scripts check defaults and absent values when a mapped column is unavailable.

EmailEvent source-parser controls include `disabled` as well as `pack`. Recipient checks sample each populated array independently and compare individual and combined matches with baseline row multisets. Single-column dynamic checks use native KQL `has_any_ipv4_prefix`, `has_any`, `has_all`, or `in~` predicates; scalar checks use equality, `has_ipv4`, or string-term `has` as appropriate. ProcessEvent uses the canonical `actorusername_has` and `targetusername_has` parameters, including termination and creation username fields. An IP or term can legitimately match multiple distinct normalized output strings.

Both Python validators explicitly include envelope recipients for `vimEmailEventProofpointTAPBlocked` and `vimEmailEventProofpointTAPDelivered`, in addition to the generic normalized To/CC/BCC checks. These parsers already implement To OR CC OR envelope filtering in version `0.1.0`. Their array-valued source envelope is exposed in normalized `Dst`: a single address as a scalar string, multiple addresses as a serialized JSON array, and an empty envelope as an empty string. The validator reconstructs that array with native KQL `parse_json`/`pack_array`, samples envelope candidates separately, and uses native `has_any` in the expected union. It does not interpret envelope-only recipients as BCC or use `Dst` for any other parser.

Recipient comparisons retain full baseline row values and multiplicities: header-only, envelope-only, and overlapping matches must return exactly the expected multiset without introducing duplicates. Empty recipient filters must preserve the baseline count, and fictitious recipients must return no rows. Missing or empty recipient columns, including `Dst` for these two Proofpoint parsers, are reported as partial matching coverage; available columns are still exercised. These checks do not expand the production schema or alter parser filtering, normalization, or signatures.

IPv4-positive tests extract and validate individual IPv4 tokens from DNS lists or command lines, and derive dot-terminated network prefixes. `commandline_has_any_ip_prefix` explicitly follows this path. IPv6-only responses, CNAMEs, and whole comma/semicolon-separated address lists are not IPv4-positive arguments. In particular, the observed Fortinet DNS discrepancy for a whole comma-separated list passed as one prefix is an unsupported-input case, not grounds to remove prefilters or relax multiset comparisons for valid individual addresses/prefixes.

Both validator copies compare single-column results by row values, not Azure Monitor SDK row object identity. Result order is ignored, but differences in values, event counts, or row multiplicities still fail. Native expected matches determine selectivity: two prefixes covering all addresses, or `/` covering all paths, are not required to reduce results. Such inputs provide partial selectivity coverage, not a fully exercised exclusion case.

Both validators batch related comparisons into one KQL request with a materialized unfiltered baseline and private `comparison_side` result tags. This applies to explicit defaults, empty filters, unavailable-column defaults, `pack` counts, scalar positive/native matches, dynamic positive/native/baseline checks, and recipient row multisets. Dynamic individual and combined matches used by a union assertion also share that request. Each actual branch still invokes the parser with the parameter under test; native predicates only produce expected results. Earlier requests may discover candidate values, but their counts and row multisets are never used as the baseline for later comparisons. Thus a current actual/native count of 15 is checked against its current baseline, not a stale discovery count of 14. Genuine missing, excessive, unrelated, ignored-filter, duplicate, or union discrepancies still fail, as do query/provider errors. These checks do not change filter predicates, timestamp contracts, exclusions, or partial-coverage limitations.

Filters spanning multiple fields (`ipaddr_has_any_prefix`, `hostname_has_any`, `username_has_any`, and `hashes_has_any`) retain default, positive, absent-value, baseline-subset, and union checks. Per-alias event counts may decrease while every alias, including an empty source alias for destination-only matches, remains present. Because the mapped alias can omit the matching field, per-value matching remains explicitly partial. Union checks enforce alias membership and count bounds; they cannot resolve overlapping matches hidden behind the same alias. These limitations do not weaken exact single-column or recipient multiset checks.

Offline regression coverage for both validators can be run from the repository root with `python -m unittest discover -s .script\tests\asimParsersTest -p test_asim_filtering_validator.py`. The tests require PyYAML and use synthetic query responses, including independently created, identity-compared iterable rows to reproduce SDK equality behavior. Snapshot regressions model telemetry changing between requests, check that related branches use exactly one comparison request, and retain defective-filter rejection cases. They do not execute KQL, identify a live telemetry writer, or establish live workspace/parser correctness.

- If all the validations that the test script performed have passed you will receive an "ok" message:

	![enter image description here](https://github.com/Azure/Azure-Sentinel/assets/126081432/e3e130e1-6f73-4479-9e1f-2cdfd8023c45)

  

- If some validations have failed you will receive error messages with a description of the reason for the failures:
![enter image description here](https://github.com/Azure/Azure-Sentinel/assets/126081432/6957eaee-5eed-4abd-b701-06fef372cd59)
![enter image description here](https://github.com/Azure/Azure-Sentinel/assets/126081432/e724599c-a653-43b9-98f4-0cd24935e5fd)



- In order to carry out the tests, data within the workspace is necessary. Some error messages indicate a lack of data in the workspace rather than a problem with the parser:
![enter image description here](https://github.com/Azure/Azure-Sentinel/assets/126081432/4707b8db-743e-4c13-9db2-bd0d91b1abc7)