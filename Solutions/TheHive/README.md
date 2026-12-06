# TheHive solution for Microsoft Sentinel

The TheHive data connector polls the TheHive REST API for cases, tasks, and alerts. For information about sending data to TheHive from Microsoft Sentinel, see the [TheHive playbooks](Playbooks/readme.md).

## Upgrade an existing data connection

1. **Before upgrading**, open the existing TheHive data connector page in Microsoft Sentinel and select **Disconnect** for the legacy connection.
2. Upgrade the TheHive solution. Open the updated data connector page and select **Add Connection**. Enter a unique **Connection Alias**, the **TheHive Base URL**, and your API key. Reusing an alias updates that connection rather than adding an independent one.
3. Use the connector's data queries to verify that new records from TheHive are arriving. Historical records alone don't confirm that the new connection is working.

If you already upgraded and cannot see or manage your legacy connection, an empty grid does not mean the legacy poller has stopped. Do not add a connection for the same endpoint until the legacy connection is confirmed disconnected. Upgrading the solution does not migrate legacy connection metadata.
