# Palo Alto PAN-OS ASIM WebSession Normalization Parser

ARM template for ASIM WebSession schema parser for Palo Alto PAN-OS.

This ASIM filtering parser supports filtering and normalizing Palo Alto PAN-OS URL filtering logs sent in the native PAN-OS syslog format to the ASIM Web Session normalized schema.
The parser reads the default PAN-OS syslog format (comma-separated values, not CEF) collected in the Syslog table by the Azure Monitor Agent (Syslog via AMA). Only THREAT records of subtype url are normalized. The CSV parsing is self-contained and does not depend on any other function.
PAN-OS writes times in the firewall's local time zone. EventStartTime and EventEndTime are converted to UTC with the offset in the high-resolution timestamp (PAN-OS 10.1 and later). When that timestamp is missing, both fall back to TimeGenerated.
EventResult is based on the firewall action. PAN-OS doesn't report the HTTP status code in the default field layout, so EventResultDetails is NA unless the record includes one.


The Advanced Security Information Model (ASIM) enables you to use and create source-agnostic content, simplifying your analysis of the data in your Microsoft Sentinel workspace.

For more information, see:

- [Normalization and the Advanced Security Information Model (ASIM)](https://aka.ms/AboutASIM)
- [Deploy all of ASIM](https://aka.ms/DeployASIM)
- [ASIM WebSession normalization schema reference](https://aka.ms/ASimWebSessionDoc)

For the changelog, see:
- [CHANGELOG](https://github.com/Azure/Azure-Sentinel/blob/master/Parsers/ASimWebSession/CHANGELOG/vimWebSessionPaloAltoPanOSSyslog.md)

<br>

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FParsers%2FASimWebSession%2FARM%2FvimWebSessionPaloAltoPanOSSyslog%2FvimWebSessionPaloAltoPanOSSyslog.json) [![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FParsers%2FASimWebSession%2FARM%2FvimWebSessionPaloAltoPanOSSyslog%2FvimWebSessionPaloAltoPanOSSyslog.json)
