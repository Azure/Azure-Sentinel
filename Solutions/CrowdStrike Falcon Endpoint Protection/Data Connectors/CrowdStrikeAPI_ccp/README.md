# CrowdStrike Falcon – API Data Connector (CCP Framework)

## **Summary**

This Microsoft Sentinel data connector enables ingestion of **security data** from **CrowdStrike Falcon**  Platform. The connector captures alerts, detections, incidents, host information, and vulnerability data from the CrowdStrike Falcon platform, providing comprehensive endpoint protection visibility.

This solution helps security teams monitor endpoints for threats, track security incidents, and maintain visibility into their security posture by sending normalized security data to **Microsoft Sentinel** in near real-time.

---

## **Features**

- Connects to the **CrowdStrike Falcon REST API** using OAuth2 authentication.
- Ingests six selectable data types into custom Log Analytics tables:
  - `CrowdStrikeAlerts` - Security alerts and threat notifications
  - `CrowdStrikeCases` - Case management that include security incident and investigations
  - `CrowdStrikeDetections` - Threat detections and behavioral analysis
  - `CrowdStrikeHosts` - Endpoint device information and status
  - `CrowdStrikeVulnerabilities` - Vulnerability data from Falcon Spotlight
  - `CrowdStrikeDiscoverHostsV2_CL` (**Preview**) - Discover asset inventory, risk factors, and system insights; separate from the existing Hosts feed
- Uses secure **OAuth 2.0 Client Credentials** for authentication with automatic token refresh.
- Supports DCR-based ingestion time transformations for optimized query performance.
- Integrates seamlessly with Sentinel analytics, hunting queries, and incident detection.

---

## **Prerequisites**

1. A valid **CrowdStrike Falcon** tenant with administrative access.
2. An **API Client** configured in CrowdStrike Falcon with:  
   - **Client ID**
   - **Client Secret**
   - **Base URL** (region-specific)
3. Appropriate API scopes assigned to the client (see scope requirements below).
4. Access to an Azure subscription with **Microsoft Sentinel** enabled and permissions to deploy Data Connectors.
5. Permissions to create and configure Data Collection Rules (DCR) in the target workspace.

---

## **Generating CrowdStrike Falcon API Credentials**

### **1. Access the Falcon Console**
1. Sign into the **CrowdStrike Falcon console**.
2. Navigate to **Support & Resources** → **API clients and keys**.

### **2. Create API Client**
1. Click **Create/Add new API client**.
2. Provide a descriptive **name** and **description** for the connector.
3. Select the required **scopes** based on the data types you want to ingest:

### **Required API Scopes by Data Type**

| **Data Type** | **CrowdStrike Scope** | **Description** |
|---------------|----------------------|-----------------|
| Alerts | `alerts:read` | Read access to security alerts |
| Cases | `cases:read` | Read access to case management |
| Detections | `detects:read` | Read access to threat detections |
| Hosts | `hosts:read` | Read access to endpoint device information |
| Discover Hosts (Preview) | **Assets: Read** (`assets:read`) | Requires the Falcon Discover entitlement as well as read access to assets |
| Vulnerabilities | `spotlight-vulnerabilities:read` | Read access to Falcon Spotlight vulnerability data |

**Note**: You can grant only the scopes for the data types you need. If you want all data types, grant all scopes listed above.

### **3. Configure API Client**
1. After creating the client, note the **Client ID** and **Client Secret** (the secret is displayed only once).
2. Identify your **Base URL** based on your CrowdStrike cloud region:

### **Base URLs by Region**

| **Region** | **Base URL** |
|------------|--------------|
| US-1 | `https://api.crowdstrike.com` |
| US-2 | `https://api.us-2.crowdstrike.com` |
| EU-1 | `https://api.eu-1.crowdstrike.com` |
| US-GOV-1 | `https://api.laggar.gcw.crowdstrike.com` |

### **4. Save Credentials**
Save the following values for connector deployment:
- **Client ID**
- **Client Secret**
- **Base URL** (from the table above)

---

## **Deployment Parameters**

When deploying the connector, you'll need to provide:

- **Base API URL**: Your region-specific CrowdStrike API endpoint
- **Client ID**: The API client identifier from CrowdStrike
- **Client Secret**: The API client secret from CrowdStrike
- **Data Types**: Select only the feeds for which the API client has permissions and product entitlements
- **Query Time Interval**: Polling interval for the selected feeds
- **Connector Alias**: A unique, stable name for this connection

### **Example Configuration**
```
Base API URL: https://api.us-2.crowdstrike.com
Client ID: a1b2c3d4e5f6g7h8i9j0
Client Secret: [Your secure client secret]
```

---

## **Deployment Instructions**

### **1. Deploy the Connector**
1. Go to **Microsoft Sentinel** → **Data Connectors**.
2. Search for "**CrowdStrike API Data Connector (via Codeless Connector Framework)**".
3. Click **Open connector page**.
4. Under **Configuration**, enter your CrowdStrike credentials:
   - **Base API URL** (region-specific)
   - **Client ID**
   - **Client Secret**
5. Choose the **Data Types** and **Query Time Interval**, and enter a unique **Connector Alias**.
6. Click **Connect**.

All six data types are selected by default for a new connection. Deselect Discover Hosts if the client lacks Assets: Read or the Falcon Discover entitlement. Updating the solution does not automatically add Discover Hosts to an existing connection; explicitly reconfigure the connection and select the new type. Keep the existing connector alias when updating a connection to preserve its resource identity.

Discover Hosts polls `/discover/combined/hosts/v1` with `risk_factors` and `system_insights` facets. It selects records whose `last_seen_timestamp` falls in each polling window, not a complete historical inventory, and does not backfill older records. `TimeGenerated` is the ingestion-transform processing time; use `LastSeenTimestamp` for the vendor observation time.

The Vulnerabilities feed continues to use its existing table and identity, with `host_info`, `cve`, and `remediation` facets added to its request.

### **2. Verify Connection**
- The connector status should show as **Connected** within a few minutes.
- Data ingestion typically begins within 5-10 minutes of successful connection.

---

## **Post-Deployment Steps**

### **1. Verify Data Ingestion**
After deployment, verify that data is flowing into Microsoft Sentinel:

1. Go to **Microsoft Sentinel** → **Logs**.
2. Run sample queries to check for data in each table:

```kql
// Check CrowdStrike Alerts
CrowdStrikeAlertsV2_CL
| take 10

// Check Crowdstrike Cases
CrowdStrikeCasesV2_CL
| take 10

// Check CrowdStrike Detections  
CrowdStrikeDetectionsV2_CL
| take 10

// Check CrowdStrike Hosts
CrowdStrikeHostsV2_CL
| take 10

// Check CrowdStrike Vulnerabilities
CrowdStrikeVulnerabilitiesV2_CL
| take 10

// Check Discover Hosts (Preview) directly
CrowdStrikeDiscoverHostsV2_CL
| project TimeGenerated, LastSeenTimestamp, Hostname
| take 10
```

The existing `CrowdStrike` union function, defined in `Parsers/CrowdStrikeApi.yaml`, is unchanged and does not include Discover Hosts. Query `CrowdStrikeDiscoverHostsV2_CL` directly; existing parser consumers are not expanded to include the new feed.

### MSEM routing metadata

Discover Hosts and Vulnerabilities attach `MSEM` as a JSON string in poller `addOnAttributes`. Their DCR stream declarations and transforms carry the string with `ConnectorName: Crowdstrike` and `ApiId: assets_window` or `vulnerabilities_window`, respectively. The destination table schemas deliberately exclude `MSEM`, `ConnectorName`, and `ApiId`; the other four feeds do not receive this metadata. This connector does not configure downstream MSEM routing, and the metadata is not an additional CrowdStrike API lookup.

Synthetic stored-table examples are available for [Discover Hosts](../../../../Sample%20Data/Custom/CrowdStrikeDiscoverHostsV2_CL.json) and [Vulnerabilities](../../../../Sample%20Data/Custom/CrowdStrikeVulnerabilitiesV2_CL.json). They illustrate destination fields, omit MSEM, and are not evidence of live ingestion or downstream delivery.

### **2. Monitor Connector Health**
- Check the connector status regularly in the **Data Connectors** page.
- Monitor ingestion metrics and error logs for any issues.

---

## **Troubleshooting**

### **Common Issues and Solutions**

#### **1. Authentication Errors (403 Forbidden)**
- **Cause**: Insufficient API scopes or incorrect credentials.
- **Solution**: 
  - Verify the Client ID and Client Secret are correct.
  - Ensure all required scopes are granted to the API client.
  - Check that the API client is enabled in CrowdStrike.

#### **2. No Data Ingestion**
- **Cause**: Incorrect Base URL or network connectivity issues.
- **Solution**:
  - Confirm the Base URL matches your CrowdStrike region.
  - Verify outbound connectivity to the CrowdStrike API endpoints.
  - Check for any firewall or proxy restrictions.

#### **3. Token Expiry Errors**
- **Cause**: Normal OAuth2 token lifecycle (tokens expire ~30 minutes).
- **Solution**: 
  - This is expected behavior; the connector automatically refreshes tokens.
  - Ensure system time synchronization is accurate.
  - Verify continuous outbound access to the token endpoint.


### **Support Resources**
- **CrowdStrike API Documentation**: Available in the Falcon console under API documentation
- **Microsoft Sentinel Documentation**: [Microsoft Learn - Sentinel Connectors](https://docs.microsoft.com/azure/sentinel/)
- **Connector Logs**: Available in the Azure portal under the data connector monitoring section

---
