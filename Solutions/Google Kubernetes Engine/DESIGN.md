# GKE ingestion design: one poller, six tables

**Decision:** Keep the existing Google Cloud Logging sink, Pub/Sub topic, subscription, and federation setup. Use one logical Sentinel CCF poller per GKE subscription and route records in the Data Collection Rule (DCR), not by assigning multiple readers to one subscription.

```text
GKE -> Cloud Logging sink -> Pub/Sub topic -> existing GKE subscription
    -> one Sentinel CCF GCP poller -> DCR input: Custom-GKELogs
    -> six filtered data flows -> six existing Log Analytics tables
```

The previous configuration had six pollers competing for the same subscription, each writing to a different DCR stream. A poller could acknowledge a valid message even if its stream's transform filtered that message out, so the intended route never saw it. With one logical poller, every pulled record is submitted to the shared stream and evaluated by all six flows. The shared input retains the source envelope; the transforms retain the existing destination schemas, including lowercase `GKEAudit.logName`. Records that match no table filter are intentionally excluded.

| Consideration | One subscription, one poller (chosen) | Multiple subscriptions |
| --- | --- | --- |
| Routing | One set of table-routing rules in the DCR. | To avoid delivering every message to every poller, split or filter the GCP feeds before delivery. This adds routing configuration to maintain alongside the DCR. |
| Customer changes | Reuse the GCP resources and identity. Upgrade the Sentinel content, disconnect the legacy collectors, and connect one collector to the existing subscription. | Create and configure more subscriptions and corresponding collectors; route-specific feeds can also require new sinks, topics, or IAM bindings. |
| Migration risk | No new GCP subscription or backlog handoff. Plan the cutover within Pub/Sub retention and verify the active poller's DCR. | More resources to provision and verify. Overlapping old and new consumers, missed cutover windows, or unfiltered fan-out can cause gaps, duplicate deliveries, or additional cost. |

**Evidence and limits:** The lab run covered all nine supported log names across all six tables. All 38 sampled log-name/ID pairs reached their intended tables, including the Data Access samples with populated `GKEAudit.logName`. One apparent duplicate was the distinct `first` and `last` entries of one Kubernetes operation. This tests sampled routing and field mapping; it does not prove full-window parity or exactly-once delivery. Pub/Sub can redeliver messages. Use the [connector test runbook](Data%20Connectors/GoogleKubernetesEngineLogs_ccp/README.md) for a bounded full-window comparison.
