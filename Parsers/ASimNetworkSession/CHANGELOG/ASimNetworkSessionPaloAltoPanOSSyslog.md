# Changelog for ASimNetworkSessionPaloAltoPanOSSyslog.yaml

## Version 0.1.0

- (2026-12-23) Initial creation of the parser
    - Normalizes Palo Alto PAN-OS TRAFFIC logs sent in the native PAN-OS syslog (CSV) format and collected in the `Syslog` table by the Azure Monitor Agent. Vendor/product are `Palo Alto`/`PanOS`.
    - The CSV parsing is self-contained and does not call any other function.
    - `EventStartTime` and `EventEndTime` are converted to UTC with the offset in the PAN-OS high-resolution timestamp (PAN-OS 10.1 and later).
