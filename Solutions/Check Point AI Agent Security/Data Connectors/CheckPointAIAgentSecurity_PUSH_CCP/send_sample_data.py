"""Send one sample Check Point AI agent risk to Microsoft Sentinel.

For connectivity testing only. The record is synthetic and its alert name starts with "[Sample]".
Do not set AGENT_ENTRA_OBJECT_ID to a production agent: Defender would show this sample risk on it.

Use it to check that a deployed Check Point AI Agent Security connector receives data, before you
connect Check Point. The record is shaped like a Copilot Studio risk: a tool call that Check Point
blocked before the agent ran it. It never carries prompts, responses or tool arguments.

Install dependencies:
    python -m pip install azure-identity azure-monitor-ingestion

Set the values Sentinel shows after "Deploy push connector resources" (the same five a customer
pastes into the Check Point Infinity Portal):
    DATA_COLLECTION_ENDPOINT
    AZURE_CLIENT_ID
    AZURE_CLIENT_SECRET
    AZURE_TENANT_ID
    LOGS_DCR_RULE_ID            (Data Collection Rule Immutable ID, dcr-...)

Optional:
    AGENT_ENTRA_OBJECT_ID       the Entra object ID of a test agent, so Defender attaches the sample to
                                it (a random GUID otherwise; never a production agent)
    AGENT_NAME                  the agent's display name

The input stream remains Custom-UnifiedAgentRisk_CL. The DCR routes records to
PartnerRiskEvents and renames ResourceId, ResourceType, and ResourceName to their
TargetResource counterparts. Do not rename these fields in the input payload.
"""

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from azure.identity import ClientSecretCredential
from azure.monitor.ingestion import LogsIngestionClient

STREAM_NAME = "Custom-UnifiedAgentRisk_CL"


def utc_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def create_sample() -> dict[str, object]:
    now = datetime.now(timezone.utc)
    alert_id = f"CP-AIAS-{now:%Y%m%d%H%M%S}"
    record: dict[str, object] = {
        # Required
        "CustomerTenantId": os.environ["AZURE_TENANT_ID"],
        "PartnerSchemaVersion": "1.0.0",
        "EventSchema": "AlertEvent",
        "EventSchemaVersion": "0.1",
        "EventType": "Alert",
        "EventSubType": "Threat",
        "SignalCategory": "RuntimeRisk",
        "EventCount": 1,
        "EventUid": f"urn:uuid:{uuid4()}",
        "EventOriginalUid": alert_id,
        "EventVendor": "Check Point",
        "EventProduct": "AI Agent Security",
        "EventStartTime": utc_timestamp(now - timedelta(minutes=10)),
        "EventEndTime": utc_timestamp(now - timedelta(minutes=5)),
        "SourceUpdatedTime": utc_timestamp(now - timedelta(minutes=1)),
        "AlertName": "[Sample] Tool call blocked: Send email",
        "EventMessage": "The agent tried to send an email with a noncompliant external address in the BCC field.",
        "EventSeverity": "High",
        "AlertStatus": "Active",
        "DetectionId": "checkpoint.copilotstudio.tool_call_blocked",
        "RiskLevel": "High",
        "EntityType": "ai-agent",
        "EntityId": os.environ.get("AGENT_ENTRA_OBJECT_ID") or str(uuid4()),
        "EntityIdType": "MicrosoftCopilotStudio",
        # Recommended
        "RuleName": "Data exfiltration through a tool call",
        "RuleDescription": "Blocks tool calls that would send data to destinations outside the organization.",
        "IdentityType": "AgenticServicePrincipal",
        "AgentName": os.environ.get("AGENT_NAME") or "Sample Copilot Studio agent",
        "AgentPlatform": "MicrosoftCopilotStudio",
        "ToolId": "sample-send-email",
        "ToolName": "Send email",
        "ToolDescription": "Sends an email to specified recipients.",
        "EventSessionId": f"sample-conversation-{now:%Y%m%d%H%M%S}",
        "EventOriginalResultDetails": "Blocked by Check Point runtime protection",
    }
    record["RawData"] = record.copy()
    return record


def main() -> None:
    credential = ClientSecretCredential(
        tenant_id=os.environ["AZURE_TENANT_ID"],
        client_id=os.environ["AZURE_CLIENT_ID"],
        client_secret=os.environ["AZURE_CLIENT_SECRET"],
    )
    client = LogsIngestionClient(endpoint=os.environ["DATA_COLLECTION_ENDPOINT"], credential=credential)
    try:
        record = create_sample()
        client.upload(rule_id=os.environ["LOGS_DCR_RULE_ID"], stream_name=STREAM_NAME, logs=[record])
        print(
            f"Uploaded sample risk (EventUid={record['EventUid']}). "
            "Query: PartnerRiskEvents | where EventVendor == 'Check Point' "
            "and EventProduct == 'AI Agent Security' | take 10"
        )
    finally:
        client.close()
        credential.close()


if __name__ == "__main__":
    main()
