# Trellix for Microsoft Sentinel

The Trellix data connector ingests Trellix ePO events into the `TrellixEvents_CL` table.

## Upgrade an existing connection

1. Before upgrading, open the legacy Trellix connector page, select **Disconnect Connector**, and confirm that the legacy connection is disconnected.
2. Upgrade the Trellix solution.
3. Open the updated connector, select **Add Trellix connection**, and reconnect using a unique **Connection Alias**.
4. In Microsoft Sentinel Logs, verify that new events from your instance are arriving in `TrellixEvents_CL`. Filter on `TrellixApiBaseUrl` to distinguish your instance from others.

If you already upgraded, an empty connection grid does not mean the legacy connection stopped. To avoid duplicate ingestion, do not add another connection for the same Trellix instance until you confirm the legacy connection is disconnected.
