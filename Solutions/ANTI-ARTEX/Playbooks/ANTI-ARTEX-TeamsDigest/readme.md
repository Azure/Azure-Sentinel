# ANTI-ARTEX: Teams digest

Optional scheduled Logic App: it runs the ANTI-ARTEX unified conclusion and posts the rows that need action to Microsoft Teams. It is not triggered by incidents and needs no automation rule.

Each step is separate and has its own confirmation: installing the solution stores the template and creates no Logic App; creating the playbook creates a disabled Logic App and two API connections; the Teams connection is authorized by you; the schedule is turned on by you.

No role is assigned by the template. With the default 70 minute recency and hourly schedule, the same row can be posted twice. The real duration of the queries and the gallery instantiation have not been tested.

The Teams digest runs the workbook conclusion, which did not change with the detection changes: there every successful Device Code sign-in, and a chain of 4 or more stages linked only by IP, are still P1.

## Steps

1. Installing the solution only stores this template: no Logic App is created.
2. Create a playbook from the template, after confirming subscription, resource group and workspace; the Logic App is created disabled.
3. Give the managed identity only Log Analytics Reader on the workspace, with its own approval.
4. Confirm the destination with its owner, then authorize the Microsoft Teams connection (API connection > Edit API connection > Authorize > Save).
5. Turn the schedule on only with a separate approval. Turning it on can send the digest immediately, because the Recurrence trigger has no startTime (https://learn.microsoft.com/en-us/azure/connectors/connectors-native-recurrence), so do not run the trigger manually afterwards.
