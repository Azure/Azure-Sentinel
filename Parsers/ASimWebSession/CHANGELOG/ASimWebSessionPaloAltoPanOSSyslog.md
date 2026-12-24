# Changelog for ASimWebSessionPaloAltoPanOSSyslog.yaml

## Version 0.1.0

- (2026-12-24) Initial creation of the parser
    - Normalizes Palo Alto PAN-OS URL filtering logs (THREAT records of subtype `url`) sent in the native PAN-OS syslog (CSV) format and collected in the `Syslog` table by the Azure Monitor Agent. Vendor/product are `Palo Alto`/`PanOS`.
    - The CSV parsing is self-contained and does not call any other function. Both field layouts that Palo Alto documents for these records are supported.
    - `EventStartTime` and `EventEndTime` are converted to UTC with the offset in the PAN-OS high-resolution timestamp (PAN-OS 10.1 and later).
    - `EventResult` is based on the firewall action. `EventResultDetails` is `NA` unless the record includes an HTTP status code.
