# Integrating Snowflake into Microsoft Sentinel
## Table Of Contents
- [Introduction](#intro)
- [Steps to obtain the Snowflake Account Identifier](#accountId)
- [Authentication requirements](#authentication)
- [Configure Personal Access Token (PAT)](#snowflake-pat)
- [Configure Snowflake OAuth](#snowflake-oauth)
- [Configure Microsoft Entra External OAuth](#external-oauth)
- [Provision connections without interactive sign-in](#unattended)
- [Rotate credentials and maintain connections](#credential-rotation)
- [Update or troubleshoot an OAuth connection](#oauth-maintenance)
- [Understand V3 row-level ingestion](#v3-ingestion)

<a name = "intro">

## Introduction
The Snowflake Codeless Connector for Microsoft Sentinel enables seamless integration of Snowflake's Login History, Query History, User-Grant, Role-Grant, Load History, Materialized View Refresh History, Roles, Tables, Table Storage Metrics, Users Logs with Microsoft Sentinel without the need for custom code.

<a name = "accountId">
  
## Steps to obtain the Snowflake Account Identifier
- Log in to your Snowflake account using your username and password.
- In the left context pane, click on your **Profile name**.
- Hover over the **Account** section to reveal additional options.
- Click on **View account details**.
- Locate and copy the **Account Identifier** for future reference or configuration needs.

<a name = "authentication">

## Authentication requirements

The Snowflake Codeless Connector Framework (CCF) connector provides three authentication choices for all ten V3 log types. PAT remains the first/default option. These settings do not change the legacy Azure Function connector or automatically migrate existing connections.

| Authentication choice | Initial connection | Renewal |
|---|---|---|
| Personal Access Token (PAT) | Unattended using an existing PAT | Replace the PAT before expiry; no automatic refresh |
| Snowflake OAuth (interactive) | User sign-in and consent | Refresh tokens while authorization remains valid; reauthorization can be required |
| Microsoft Entra External OAuth (unattended) | Application client ID/secret, after administrator provisioning | Obtain new access tokens using client credentials; replace the secret before expiry |

**Release status:** External OAuth and the unattended ARM example are source additions for 3.2.5. They have not yet been qualified against live Entra, Snowflake, and CCF endpoints. Existing 3.2.4 package artifacts do not contain this enhancement; a successfully rebuilt and installed 3.2.5 package is required. Do not treat source checks as proof of deployment, access-token renewal, or ingestion.

For SQL API requests, PAT pollers send `X-Snowflake-Authorization-Token-Type: PROGRAMMATIC_ACCESS_TOKEN`; OAuth pollers send `X-Snowflake-Authorization-Token-Type: OAUTH`. Snowflake can infer the token type if this optional header is omitted, but the connector retains the explicit value for each method. The poller conditions are mutually exclusive, so a PAT token is never labeled `OAUTH` and an OAuth token is never labeled `PROGRAMMATIC_ACCESS_TOKEN`. These headers do not configure the OAuth authorization or token endpoints. See [Snowflake SQL API authentication](https://docs.snowflake.com/en/developer-guide/sql-api/authenticating).

Use the account hostname prefix as the **Snowflake Account Identifier**, for example `exampleorg-prod` for `https://exampleorg-prod.snowflakecomputing.com`. Do not include `https://`, `.snowflakecomputing.com`, or a URL path in this field.

Before connecting:

- Configure a least-privilege Snowflake role that can read the selected `SNOWFLAKE.ACCOUNT_USAGE` views. Some views require different Snowflake database roles; confirm access to every selected view.
- Ensure that the mapped user has an accessible default warehouse and the necessary warehouse usage privileges. The connector does not set a role or warehouse in its SQL requests.
- Allow the connector's outbound traffic through your existing Snowflake network policy. OAuth does not require opening the account to all IP addresses.
- Enter secrets only in the connector's password fields. Never put secrets, authorization codes, or tokens in source files or support requests.

<a name = "snowflake-pat">

## Configure Personal Access Token (PAT)

1. Generate a [Snowflake programmatic access token](https://docs.snowflake.com/en/user-guide/programmatic-access-tokens) for a least-privilege user with access to the selected views and an accessible default warehouse. If the token is role-restricted, that role must have the required access.
2. Ensure Snowflake authentication policies permit `PROGRAMMATIC_ACCESS_TOKEN` and that the applicable network policy allows the connector's outbound traffic. Do not disable network-policy enforcement to connect.
3. In Microsoft Sentinel, open the Snowflake CCF connector and select **Add Account**. Enter a unique connection alias, select the log types, and enter the account identifier.
4. Leave **Authentication method** set to **Personal Access Token (PAT)** and enter the token in the masked **Snowflake Personal Access Token** field. Do not include the `Bearer` prefix.
5. Connect. OAuth client credentials, an authorization URL, and interactive consent are not needed for this option.

The connector sends the PAT as a bearer token through its secret API-key authentication configuration, with `X-Snowflake-Authorization-Token-Type: PROGRAMMATIC_ACCESS_TOKEN`. PATs are not automatically refreshed: monitor expiration and revocation, then update the PAT connection using the same alias before the token expires.

Changing the radio selection alone does not modify existing connections. Each authentication mode uses separate resource identities. To switch methods, record the alias and selected log types, stop/delete the previous connection rows, then create and verify the replacement. Do not leave both methods collecting the same account and log types.

<a name = "snowflake-oauth">

## Configure Snowflake OAuth

This option uses Snowflake as the authorization server, with the `authorization_code` grant and `refresh_token` scope. It is not the External OAuth client credentials flow.

1. Have an authorized Snowflake administrator create a confidential custom OAuth integration. For example:

   ```sql
   CREATE SECURITY INTEGRATION SENTINEL_OAUTH
     TYPE = OAUTH
     ENABLED = TRUE
     OAUTH_CLIENT = CUSTOM
     OAUTH_CLIENT_TYPE = 'CONFIDENTIAL'
     OAUTH_REDIRECT_URI = 'https://portal.azure.com/TokenAuthorize/ExtensionName/Microsoft_Azure_Security_Insights'
     OAUTH_ISSUE_REFRESH_TOKENS = TRUE;
   ```

   For an existing integration, register the exact callback shown in the connector OAuth form using `OAUTH_REDIRECT_URI` or `OAUTH_ALTERNATE_REDIRECT_URIS` before reconnecting. The callback must match exactly, including its hostname and path. This package resolves `RedirectUri` dynamically per Azure cloud using `environment().portal` (for example, `https://portal.azure.com/TokenAuthorize/ExtensionName/Microsoft_Azure_Security_Insights` in Azure Public Cloud, `https://portal.azure.us/...` in Azure US Government, and `https://portal.azure.cn/...` in Azure China). Non-production or alternate portal hostnames (such as `ms.portal.azure.com`) are not interchangeable unless registered.

2. Obtain the integration's client ID and client secret securely:

   ```sql
   SELECT SYSTEM$SHOW_OAUTH_CLIENT_SECRETS('SENTINEL_OAUTH');
   ```

3. Configure the consenting user's default role and warehouse to meet the prerequisites above. The requested scope does not specify a role, so Snowflake uses the user's default role. Do not use `ACCOUNTADMIN` or `SECURITYADMIN` as the connector's runtime role.
4. In Microsoft Sentinel, open the Snowflake CCF connector and select **Add Account**. Enter a unique connection alias, select the log types, enter the account identifier, and select **Snowflake OAuth (interactive)** under **Authentication method**. The PAT field is replaced by the OAuth settings.
5. Enter the full authorization URL for that same account, for example `https://<account-identifier>.snowflakecomputing.com/oauth/authorize`. Enter a literal HTTPS URL, not an ARM expression or a `{{accountId}}` placeholder.
6. Enter the integration's client ID and client secret, then connect and complete the Snowflake sign-in and consent flow.

The token endpoint is derived from the account identifier as `https://<accountId>.snowflakecomputing.com/oauth/token-request`. Token requests use form encoding and HTTP Basic client authentication. SQL API requests use a bearer token with `X-Snowflake-Authorization-Token-Type: OAUTH`.

The OAuth field names and authorization-code settings retain the packaged 3.2.3 contract, including `RedirectUri` and `Scope`, while the callback uses the production Azure portal URI above. The authorization URL is the entered `authorizationEndpoint` with the client ID, encoded redirect URI, `scope=refresh_token`, and `response_type=code` added by the connector UI. This authorization URL is distinct from the `/oauth/token-request` endpoint used to exchange the resulting code and refresh tokens. PAT authentication does not use either OAuth endpoint.

Refresh tokens have a finite lifetime; enabling them does not create permanent access. Monitor token expiry, revoked consent, and secret rotation. Integrations that require additional grant mechanisms such as PKCE or private-key JWT are not configured by this client-secret connector.

See [Configure Snowflake OAuth for custom clients](https://docs.snowflake.com/en/user-guide/oauth-custom) for integration settings, refresh-token policies, and role restrictions.

<a name = "external-oauth">

## Configure Microsoft Entra External OAuth

This is a distinct `EXTERNAL_OAUTH` integration, not the Snowflake custom OAuth integration above. It uses application permissions and `client_credentials`, without a user, redirect URI, authorization code, or refresh token. The token endpoint resolves dynamically per Azure cloud using `environment().authentication.loginEndpoint` (for example, `https://login.microsoftonline.com` in Azure Public Cloud, `https://login.microsoftonline.us` in Azure US Government, and `https://login.chinacloudapi.cn` in Azure China). Certificates, managed identity, workload identity federation, and other identity providers are not implemented by this mode.

Provisioning these directory objects and assignments can be automated by an appropriately authorized administrator; the connector does not create them or grant itself permissions.

### Step 1: Register the Snowflake resource application in Microsoft Entra ID

1. In the Azure portal, go to **Microsoft Entra ID** > **App registrations** > **New registration**.
   - **Name:** for example, `Snowflake-Sentinel-Resource`.
   - **Supported account types:** single tenant (**Accounts in this organizational directory only**).
   - Select **Register**.
2. Go to **Expose an API** > **Add** next to **Application ID URI**, accept the default `api://<resource-application-id>` (or set your custom URI), and select **Save**. Record this value for the Sentinel **Snowflake Resource Application ID URI** field.
3. Go to **App roles** > **Create app role**:
   - **Display name:** `Snowflake Sentinel Reader`
   - **Allowed member types:** **Applications** (`allowedMemberTypes: ["Application"]`)
   - **Value:** `session:role:SENTINEL_READER` (use the exact name of a least-privilege Snowflake role, not an administrative role)
   - **Description:** `Allows unattended Sentinel connector to query Snowflake ACCOUNT_USAGE`
   - Keep **Do you want to enable this app role?** checked (`isEnabled: true`) and select **Apply**.
4. *(Recommended)* Go to **Manifest**, set `"requestedAccessTokenVersion": 2` under `"api"` so Entra issues v2.0 access tokens, and select **Save**. (The v2 token endpoint alone does not guarantee a v2 access token; Step 3 verifies the actual claims.)

### Step 2: Register the Sentinel client application in Microsoft Entra ID

1. Go to **Microsoft Entra ID** > **App registrations** > **New registration**.
   - **Name:** for example, `Snowflake-Sentinel-Client`.
   - **Supported account types:** single tenant.
   - Select **Register**.
2. On the client app's **Overview** page:
   - Record **Directory (tenant) ID** (used for **Microsoft Entra Tenant ID**).
   - Record **Application (client) ID** (used for **Microsoft Entra Application (client) ID**).
   - Select the link next to **Managed application in local directory** to open the Enterprise Application (service principal) and record its **Object ID** (`oid`). For app-only tokens, Snowflake maps this client **service principal object ID** (`oid`) to `LOGIN_NAME` — do not use the application/client ID, the app registration's object ID, or a delegated user's UPN.
3. Go to **Certificates & secrets** > **Client secrets** > **New client secret**, set an expiration, select **Add**, and record the secret **Value** (not its Secret ID) for **Microsoft Entra Client Secret**.
4. Go to **API permissions** > **Add a permission**:
   - Select the **My APIs** tab (newly registered apps appear immediately under **My APIs** even if **APIs my organization uses** has not indexed them yet) and choose your `Snowflake-Sentinel-Resource` app.
   - Select **Application permissions**, check `session:role:SENTINEL_READER`, and select **Add permissions**.
   - Select **Grant admin consent for \<tenant\>** and confirm the status shows granted.

### Step 3: Obtain and inspect a test access token locally

Before configuring Snowflake, request a test access token and inspect its claims **locally** (never paste tokens into an external web decoder or support request):

```powershell
$tenantId     = "<your-tenant-id>"
$clientId     = "<client-application-id>"
$clientSecret = "<client-secret-value>"
$resourceUri  = "api://<resource-application-id>"

$resp = Invoke-RestMethod -Method Post `
  -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" `
  -ContentType "application/x-www-form-urlencoded" `
  -Body @{
    client_id     = $clientId
    client_secret = $clientSecret
    scope         = "$resourceUri/.default"
    grant_type    = "client_credentials"
  }

$payload = $resp.access_token.Split('.')[1]
$payload = $payload.PadRight($payload.Length + ((4 - $payload.Length % 4) % 4), '=').Replace('-','+').Replace('_','/')
[System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($payload)) | ConvertFrom-Json |
  Select-Object ver, iss, aud, tid, oid, roles
```

Verify the decoded claims:
- `roles` contains `session:role:SENTINEL_READER`.
- Record the exact `iss`, `aud`, and `oid` values. Depending on access-token version, `aud` can be the Application ID URI or the resource application's client ID (never substitute the requesting client's ID).
- Determine the matching OpenID metadata `jwks_uri`:
  - For v2.0 tokens (`iss` = `https://login.microsoftonline.com/<tenant-id>/v2.0`): `https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys`
  - For v1.0 tokens (`iss` = `https://sts.windows.net/<tenant-id>/`): `https://login.microsoftonline.com/<tenant-id>/discovery/keys`

### Step 4: Configure the role, service user, and `EXTERNAL_OAUTH` integration in Snowflake

Run `SHOW WAREHOUSES;` in Snowflake to identify the collection warehouse (for example, `COMPUTE_WH` or a dedicated X-Small auto-suspending warehouse). Then have an authorized Snowflake administrator run:

```sql
-- 1. Create a least-privilege role with warehouse and ACCOUNT_USAGE read access
CREATE ROLE IF NOT EXISTS SENTINEL_READER;
GRANT USAGE ON WAREHOUSE <collection_warehouse> TO ROLE SENTINEL_READER;
GRANT IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE TO ROLE SENTINEL_READER;

-- 2. Create a dedicated SERVICE user mapped to the client service principal object ID (oid)
CREATE USER SENTINEL_ENTRA_COLLECTOR
  TYPE = SERVICE
  LOGIN_NAME = '<oid-from-step-3>'
  DEFAULT_ROLE = SENTINEL_READER
  DEFAULT_WAREHOUSE = <collection_warehouse>;
GRANT ROLE SENTINEL_READER TO USER SENTINEL_ENTRA_COLLECTOR;

-- 3. Create the External OAuth security integration using the exact iss, jwks_uri, and aud from Step 3
CREATE SECURITY INTEGRATION SENTINEL_ENTRA_EXTERNAL_OAUTH
  TYPE = EXTERNAL_OAUTH
  ENABLED = TRUE
  EXTERNAL_OAUTH_TYPE = AZURE
  EXTERNAL_OAUTH_ISSUER = '<exact-iss-claim>'
  EXTERNAL_OAUTH_JWS_KEYS_URL = '<issuer-metadata-jwks_uri>'
  EXTERNAL_OAUTH_AUDIENCE_LIST = ('<exact-aud-claim>')
  EXTERNAL_OAUTH_TOKEN_USER_MAPPING_CLAIM = 'oid'
  EXTERNAL_OAUTH_SNOWFLAKE_USER_MAPPING_ATTRIBUTE = 'LOGIN_NAME'
  EXTERNAL_OAUTH_ALLOWED_ROLES_LIST = ('SENTINEL_READER')
  EXTERNAL_OAUTH_ANY_ROLE_MODE = DISABLE;
```

Preserve applicable network and authentication policies. Do not grant broad administrator roles or enable unrestricted role switching to work around authentication failures. Follow [Snowflake's Microsoft Entra External OAuth setup](https://docs.snowflake.com/en/user-guide/oauth-azure) and the [External OAuth integration reference](https://docs.snowflake.com/en/sql-reference/sql/create-security-integration-oauth-external); delegated-user examples require different identity mapping from this app-only flow.

### Step 5: Connect in Microsoft Sentinel

In Microsoft Sentinel, open the Snowflake CCF connector, select **Add Account**, enter the shared connection alias, account identifier, and log types, and select **Microsoft Entra External OAuth (unattended)**:

| Sentinel field | Value to enter |
|---|---|
| **Microsoft Entra Tenant ID** | Directory (tenant) ID GUID from Step 2 |
| **Microsoft Entra Application (client) ID** | Client application's ID GUID from Step 2 |
| **Microsoft Entra Client Secret** | Client secret **Value** (not its Secret ID) from Step 2 |
| **Snowflake Resource Application ID URI** | Resource app's Application ID URI from Step 1 (for example `api://<resource-application-id>`). Do not enter `/.default`; a trailing slash is removed before appending `/.default`. |

The poller requests tokens from `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token`, sends client credentials in the form body, and requests `<resource-application-id-uri>/.default`. SQL requests use the same `OAUTH` header as interactive OAuth. An OAuthForm, authorization URL, and portal callback are not used in this branch.

Before production rollout, qualify creation, repeat deployment, query permissions for every selected view, token reacquisition beyond the first access-token expiry, client-secret rotation, and resumed ingestion. Monitor connector failures and table freshness with the existing 120-minute query delay in mind. Successful initial authentication does not establish unattended renewal.

<a name = "unattended">

## Provision connections without interactive sign-in

Installing the solution creates connector definitions, tables, and DCR resources; it does **not** create an authenticated account connection. The [connection ARM example](Examples/azuredeploy-connection.json) deploys the installed Snowflake `ResourcesDataConnector` content template, avoiding duplicated SQL, paging, or DCR-stream definitions. It supports PAT and Entra External OAuth only. Interactive OAuth still requires user consent.

1. First build and install a package containing the requested authentication mode. Identify the installed Snowflake `contentTemplates` resource with `properties.contentKind == ResourcesDataConnector` and the Snowflake display name. Supply its final name segment as `connectionTemplateName`; do not pass a `DataConnector` definition template, full resource ID, or assume the solution version equals the connector-content version. Inspect `properties.mainTemplate.parameters` to confirm that it contains the selected mode's parameters.
2. Use an existing DCR with the ten Snowflake V3 streams and tables. Supply its **immutable ID** and its DCE **logs-ingestion endpoint URL**, not either resource's ARM ID. The deployment identity needs access to the content template, nested deployments, and Sentinel connector/metadata resources at the target workspace.
3. Copy [connection.parameters.json](Examples/connection.parameters.json) to a private deployment location and replace every placeholder. Supply the credential through the included Key Vault reference. Configure the vault for ARM template deployment and grant the deployment identity the required `Microsoft.KeyVault/vaults/deploy/action` permission; see [Key Vault parameter references](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/key-vault-parameter).
4. For PAT, set `authenticationMethod` to `PAT`, point the Key Vault reference at the PAT, and remove the three `externalOAuth*` non-secret parameter entries. For External OAuth, complete all Entra/Snowflake prerequisites above and supply those entries. Credentials are mandatory secure parameters with no defaults, are passed only to the selected mode, and are not emitted as outputs.
5. In your authorized deployment environment, deploy from this directory after reviewing the parameters:

   ```powershell
   az deployment group create `
     --resource-group "<workspace-resource-group>" `
     --name "snowflake-connection-<stable-alias>" `
     --template-file ".\Examples\azuredeploy-connection.json" `
     --parameters "@<private-parameters-file>"
   ```

Do not enable request-body/debug logging, print tokens or parameter payloads, or put a secret on the command line. The Key Vault reference resolves at deployment time; changing the vault secret alone does **not** update existing pollers. This example does not provision Entra applications, consent, Snowflake integrations, or privileges.

### Upgrade and resource identity

- A solution-only upgrade is expected to leave untouched existing PAT/OAuth connections collecting while their credentials and permissions remain valid. This is not a guarantee for automation that recreates or updates connection resources.
- Legacy 3.2.2 PAT IaC used `apikey` and unsuffixed resource names. This release uses `personalAccessToken` and `_PAT` names. Existing templates are **not drop-in compatible**: do not redeploy legacy IaC against the new schema without reviewing actual resource IDs.
- Interactive OAuth keeps unsuffixed names; External OAuth adds `_EXTERNAL_OAUTH`. Each includes the hash of the connection alias. Workspace, alias, authentication mode, and selected log types must remain stable for same-resource credential updates. Poller name expressions use the workspace parameter directly so the stored connection template can be deployed through ARM, not just the portal.
- Incremental deployment does not delete pollers for deselected log types, old aliases, or previous authentication modes. Inventory and explicitly remove only the superseded connection resources after planning the cutover; otherwise both can ingest the same data. The example is not an automatic migration or cleanup tool.

<a name = "credential-rotation">

## Rotate credentials and maintain connections

- **PAT:** Have an independently authenticated, authorized Snowflake principal generate/rotate the PAT. A session authenticated using a PAT cannot rotate that same user's PAT. Use Snowflake's supported overlap period, store the replacement securely, and redeploy the same connection resources before expiry. Verify collection, then revoke the old token after all consumers have moved. See [PAT rotation](https://docs.snowflake.com/en/sql-reference/sql/alter-user-rotate-programmatic-access-token).
- **Entra External OAuth:** Create a replacement client secret while the old one remains valid, update Key Vault, and redeploy every affected connection with unchanged identity and selected log types. Verify a new token can be obtained with the replacement and that CCF continues collecting beyond an access-token lifetime before deleting the old secret. There is no refresh token or user re-consent during normal renewal; expiry/revocation of credentials, removed role assignments, or disabled identities still stop collection.
- **Snowflake interactive OAuth:** Preserve the existing refresh-token flow. Client-secret/integration changes, revoked consent, and refresh-token expiry can require interactive reauthorization; this mode is not unattended onboarding.

<a name = "oauth-maintenance">

## Update or troubleshoot an OAuth connection

- To update an OAuth connection, use the same connection alias and reauthorize with the integration's current credentials.
- When migrating from PAT, record the existing connection alias and selected log types, delete the existing connection rows for that alias, then reconnect using Snowflake OAuth. Verify the replacement connection before leaving it unattended; avoid running duplicate connections for the same log types.
- For a redirect mismatch, compare the integration's registered URI with the exact callback above and confirm that the authorization URL and account identifier refer to the same Snowflake account.
- If the authorization URL contains `redirect_uri=undefined` or `scope=undefined`, the connector UI did not receive its OAuth metadata. Update the connector definition and connection template together from the rebuilt package, close and reopen the connector page, and retry. The URL must contain the encoded callback above and `scope=refresh_token`. Do not register `undefined` as a Snowflake callback.
- For Snowflake OAuth refresh failures, check refresh-token lifetime, revoked consent, client-secret validity, and integration policy, then reauthorize.
 
- If authentication succeeds but queries fail, check warehouse access and privileges for every selected `ACCOUNT_USAGE` view. Do not broaden network or role permissions just to suppress an error.
- The connector retains the existing 120-minute query delay for `ACCOUNT_USAGE` latency. A successful connection does not imply immediate log arrival.

<a name = "v3-ingestion">

## Understand V3 row-level ingestion

The Snowflake SQL API returns query results in a `data` array. Each array element represents one Snowflake record. The values are positional, and the response does not include source column names.

For example:

```json
{
  "data": [
    ["1001", "2026-09-22 10:00:00.000 +0000", "LOGIN", "USER_A"],
    ["1002", "2026-09-22 10:01:00.000 +0000", "LOGIN", "USER_B"]
  ]
}
```

### Why V3 was introduced

Earlier connector versions stored the result array in a generic `Data` column. At query time, the parser used `mv-expand` to expand the multivalue array and extract values into named fields. 
V3 instead ingests each Snowflake record as a separate Log Analytics row with named columns. This design makes fields available for direct query and removes query-time array expansion for V3 data.

### How the connector processes V3 data

The connector processes the response as follows:

1. The connector uses the `$.data` JSONPath expression to select the Snowflake result array.
1. The SCUBA processing service applies `/ASI/Microsoft/MvExpandTransformer` to expand the array into individual records.
1. The transformer exposes the values in each positional record as `col0`, `col1`, `col2`, through `colN`.
1. The data collection rule (DCR) maps each positional field to the corresponding Snowflake column name.
1. The DCR writes the named fields to the appropriate `Snowflake*V3_CL` table.

For example, the transformer presents an expanded Login History record to the DCR in the following form:

```text
col0 = "1001"
col1 = "2026-09-22 10:00:00.000 +0000"
col2 = "LOGIN"
col3 = "USER_A"
```

The DCR converts the positional fields into named columns:

```kusto
source
| project
    TimeGenerated = now(),
    SnowflakeAccountIdentifier = tostring(accountId),
    EventId = tostring(col0),
    EventTimestamp = tostring(col1),
    EventType = tostring(col2),
    UserName = tostring(col3)
```

The resulting Log Analytics record contains named fields such as `EventId`, `EventTimestamp`, `EventType`, and `UserName`.

> [!IMPORTANT]
> The positional order is part of the ingestion contract. When you add, remove, or reorder a column in a Snowflake `SELECT` statement, update all related components.

Keep the following components aligned:

- The column order in the Snowflake SQL statement.
- The DCR stream declaration from `col0` through `colN`.
- The index-to-name mapping in `transformKql`.
- The destination V3 table schema.
- The V3 parser mapping.
