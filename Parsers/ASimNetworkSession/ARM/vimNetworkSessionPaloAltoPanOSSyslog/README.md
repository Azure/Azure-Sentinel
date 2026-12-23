# Palo Alto PAN-OS ASIM NetworkSession Normalization Parser

ARM template for ASIM NetworkSession schema parser for Palo Alto PAN-OS.

This ASIM filtering parser supports filtering and normalizing Palo Alto PAN-OS TRAFFIC logs sent in the native PAN-OS syslog format to the ASIM Network Session normalized schema.
The parser reads the default PAN-OS syslog format (comma-separated values, not CEF) collected in the Syslog table by the Azure Monitor Agent (Syslog via AMA). Only TRAFFIC records are normalized. The CSV parsing is self-contained and does not depend on any other function.
PAN-OS writes times in the firewall's local time zone. EventStartTime and EventEndTime are converted to UTC with the offset in the high-resolution timestamp (PAN-OS 10.1 and later). When that timestamp is missing, EventEndTime falls back to TimeGenerated and EventStartTime is derived from the elapsed time.


The Advanced Security Information Model (ASIM) enables you to use and create source-agnostic content, simplifying your analysis of the data in your Microsoft Sentinel workspace.

For more information, see:

- [Normalization and the Advanced Security Information Model (ASIM)](https://aka.ms/AboutASIM)
- [Deploy all of ASIM](https://aka.ms/DeployASIM)
- [ASIM NetworkSession normalization schema reference](https://aka.ms/ASimNetworkSessionDoc)

For the changelog, see:
- [CHANGELOG](https://github.com/Azure/Azure-Sentinel/blob/master/Parsers/ASimNetworkSession/CHANGELOG/vimNetworkSessionPaloAltoPanOSSyslog.md)

<br>

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FParsers%2FASimNetworkSession%2FARM%2FvimNetworkSessionPaloAltoPanOSSyslog%2FvimNetworkSessionPaloAltoPanOSSyslog.json) [![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FParsers%2FASimNetworkSession%2FARM%2FvimNetworkSessionPaloAltoPanOSSyslog%2FvimNetworkSessionPaloAltoPanOSSyslog.json)
