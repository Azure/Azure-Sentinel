# Palo Alto PAN-OS - Community Edition

Microsoft Sentinel content for Palo Alto Networks firewalls that send **native syslog (default CSV format)** through the **Syslog via AMA** connector. Related issue: [#14458](https://github.com/Azure/Azure-Sentinel/issues/14458).

Community-supported. Not an official Palo Alto Networks product.

## Contents

| Type | Items |
|---|---|
| Parser | `PaloAltoPANOS` |
| Analytic rules | Potential beaconing, internal to external port scanning, nmap top 100 scan, threat signatures from unusual IP addresses |
| Hunting queries | Potential beaconing, high-risk ports |
| Workbooks | Palo Alto PAN-OS Overview (Syslog), Palo Alto PAN-OS Network Threat (Syslog) |

The rules, hunting queries and workbooks are adapted from the `PaloAlto-PAN-OS` (CEF) solution. The parser returns the same column names as `CommonSecurityLog`, plus readable aliases such as `RuleName`, `SourceZone` and `ThreatName`.

## Setup

### 1. Collector
1. Install the **Syslog** solution and open the **Syslog via AMA** connector.
2. Create a data collection rule for the Linux forwarder. Collect the facility the firewall will use, with minimum level **LOG_INFO**.
3. Run the forwarder installation script shown on the connector page.

Use a facility that nothing else on the forwarder uses (for example `LOG_LOCAL4`) so that you do not also ingest the forwarder's own logs.

### 2. Firewall
1. **Device > Server Profiles > Syslog**: add the forwarder. Format **BSD**, facility as chosen above, **Custom Log Format** left at default.
2. **Objects > Log Forwarding**: add match lists for `traffic`, `threat` and any other type you need, using that syslog profile. Attach the profile to your security rules.
3. **Device > Log Settings**: add the syslog profile under **System**, **Configuration** and, if used, **GlobalProtect**, **HIP Match** and **User-ID**.
4. For zone protection (scan and flood) logs, also set **Log Setting** on the zone under **Network > Zones**.
5. Commit.

Logging at session start roughly doubles traffic log volume. Log at session end unless you need both.

### 3. Verify
```kusto
PaloAltoPANOS
| where TimeGenerated > ago(1h)
| summarize count() by Activity, DeviceEventClassID, DeviceName
```

## Supported log types

| Log type | Parsing | Tested with |
|---|---|---|
| TRAFFIC, SYSTEM, CONFIG (default format) | Full | Live PAN-OS logs (config version 2818) and public samples |
| THREAT | Full | Live `scan` logs; `url`, `file`, `wildfire`, `vulnerability`, `spyware`, `virus` with public samples only |
| GLOBALPROTECT, AUDIT, CONFIG with change details | Full | Public samples only |
| AUTHENTICATION, USERID, HIPMATCH, DECRYPTION | User, IP, virtual system and device name | Public samples only |
| Other types | Common header; raw values in `PanOSFields` | Public samples only |

## Notes
- `EventTime` and `StartTime` are converted to UTC with the offset in the high-resolution timestamp. If a log has no such timestamp, the firewall's local time is returned unchanged.
- `LogSeverity` contains the PAN-OS text value (`informational` to `critical`), not the CEF number.
- Tunnel inspection logs (type `START`/`END`) are not parsed.
- `Sample Data/PaloAltoPANOS_Syslog.json` contains sanitized records.
