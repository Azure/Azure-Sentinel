# Akamai DataStream 2 Web Logs (CCF) - Implementation Guide

This guide describes how to onboard Akamai DataStream 2 web logs (the Delivery / CDN
edge HTTP access traffic) into Microsoft Sentinel using the Codeless Connector
Framework (CCF) blob pattern.

Akamai DataStream 2 delivers the logs as gzip-compressed JSON blobs to an Azure Storage
container. The connector subscribes to blob-created events through Event Grid and an
Azure Storage queue, fetches each blob, applies a Data Collection Rule (DCR)
transformation, and writes the result to the `AkamaiDataStreamWebLog_CL` table. There is
no agent and no on-premises collector.

> This connector is for the Akamai CDN web logs. It is separate from the Akamai Security
> Events (SIEM) connector, which only carries requests that triggered a security rule.
> The two run side by side and populate different tables.

## Prerequisites

- A Microsoft Sentinel enabled Log Analytics workspace.
- Microsoft Sentinel Contributor or workspace Contributor role.
- Owner or User Access Administrator on the storage account, so the connector service
  principal role assignments can be created at Connect.
- The Azure Storage account and the Microsoft Sentinel workspace must be in the **same
  subscription and the same resource group**. Otherwise Connect fails with
  `CreateDataFlowResources not defined`.
- The storage account must have **hierarchical namespace enabled (ADLS Gen2)**.
- The `Microsoft.EventGrid` resource provider registered on the subscription.
- Akamai Control Center access with DataStream enabled on the contract.

## 1. Create the Azure resources

### 1.1 Create the storage account

1. In the Azure Portal, search for **Storage accounts** and click **Create**.
2. Under **Project details**, select the same subscription and resource group as the
   Sentinel workspace.
3. Enter a **Storage account name** (for example `akamaidatastream1`) and a **Region**.
4. Set **Primary service** to Azure Blob Storage or Azure Data Lake Storage, and
   **Primary workload** to **Big Data Analytics**. This enables hierarchical namespace.
5. Keep **Performance** on Standard and choose a redundancy option.

![Storage account Basics tab with the Big Data Analytics workload](images/01-storage-account-basics.png)

6. On the **Advanced** tab, confirm **Enable hierarchical namespace** is ticked. This is
   the mandatory setting for the CCF blob connector.

![Advanced tab with hierarchical namespace enabled](images/02-hierarchical-namespace.png)

7. Click **Review and create**, then **Create**.

### 1.2 Create the blob container

1. Open the storage account, go to **Data storage** then **Containers**.
2. Click **Add container**, name it (for example `akamai-weblogs`), keep access level
   **Private**, and click **Create**.

![Creating the private blob container](images/03-create-container.png)

3. Open the container properties and note the container URL. It is used in both Akamai
   and the Sentinel Connect step:

```
https://akamaidatastream1.blob.core.windows.net/akamai-weblogs
```

![The created container and its URL](images/04-container-url.png)

### 1.3 Register the Event Grid provider

1. Open the subscription, go to **Settings** then **Resource providers**.
2. Search for `Microsoft.EventGrid`. If it is not Registered, select it and click
   **Register**.

![The Microsoft.EventGrid provider registered](images/05-eventgrid-provider.png)

### 1.4 Retrieve the storage account access key

1. In the storage account, go to **Security + networking** then **Access keys**.
2. Next to **key1**, click **Show** on the Key field and copy the value. Akamai uses this
   key with the account name and container name.

![The storage account access keys blade](images/06-access-keys.png)

> Do not rotate the key after Akamai starts using it, that breaks the stream until Akamai
> is updated with the new key.

## 2. Deploy the solution in Microsoft Sentinel

Deploy the Akamai DataStream CCF solution. This creates the connector definition, the
DCR, the `AkamaiDataStreamWebLog_CL` table and the Data Collection Endpoint.

1. Install from the Microsoft Sentinel **Content Hub** once published, or
2. Deploy `Package/mainTemplate.json` via **Deploy a custom template**, set the target
   workspace and location, and deploy.
3. The connector then appears under **Configuration** then **Data connectors** with a
   Disconnected status.

![The connector listed in Microsoft Sentinel](images/07-connector-listed.png)

## 3. Configure the Akamai DataStream 2 stream

In Akamai Control Center, create and activate a DataStream 2 stream that delivers the web
logs to the storage container.

1. Go to **Common Services** then **DataStream**, and click **Create stream**.
2. Enter a stream name and select the group and property or properties to include.
3. For the log type, select **Delivery (CDN)**. Not the Security (SIEM) events.
4. Under **Data sets**, select all delivery fields.
5. For the destination, select **Azure Storage** and enter:
   - **Storage account name**: `akamaidatastream1`
   - **Container name**: `akamai-weblogs`
   - **Access key**: paste `key1` copied in step 1.4. This is the only place the key is
     entered.
   - **Path**: for example `akamai/weblogs/{%Y/%m/%d}`
6. Set the **Log format** to **JSON**.
7. Enable **Send compressed data** (gzip).
8. Set the push frequency to 30 or 60 seconds, then review and **activate** the stream on
   the production network.

> JSON format and gzip compression are both required for the connector to read the blobs.
>
> The access key is entered only here, in Akamai. It is never configured in Sentinel. The
> Sentinel connector authenticates to Azure separately with its own service principal
> (step 4).

After activation, wait a few minutes and confirm gzip JSON blobs appear in the
`akamai-weblogs` container under the configured path.

## 4. Connect the connector in Microsoft Sentinel

1. In Sentinel, go to **Data connectors**, open **Akamai DataStream 2 Web Logs** and
   select **Open connector page**.

![The connector page with prerequisites and the Connect form](images/08-connector-connect.png)

2. Click **Grant tenant-wide admin consent** to create the connector service principal,
   then click refresh to retrieve the service principal ID. This requires a tenant
   administrator.
3. Fill in the form:
   - **Blob container URL**: `https://akamaidatastream1.blob.core.windows.net/akamai-weblogs`
   - **Storage account resource group name**: for example `rg-weu-rnd`
   - **Storage account location**: for example `westeurope`
   - **Storage account subscription id**: the subscription holding the storage account
   - **Event grid topic name**: leave empty unless one already exists
4. Click **Connect**.

> Connect deploys the Event Grid system topic, the notification queue and the dead-letter
> queue, and grants the service principal the Storage Blob Data Reader and Storage Queue
> Data Contributor roles on the storage account.

## 5. Validation

1. Confirm the connector shows **Connected**.
2. Check poller health:

```kql
SentinelHealth
| where TimeGenerated > ago(1d)
| where SentinelResourceType == "Data connector"
| where SentinelResourceName has "Akamai"
| project TimeGenerated, OperationName, Status, Description
| order by TimeGenerated desc
```

3. Confirm rows are landing:

```kql
AkamaiDataStreamWebLog_CL
| take 10
```

Allow a few minutes for the first blobs to move through the queue and the DCR.

## Data flow summary

```
Akamai edge + DataStream 2
      |  push gzip JSON (storage key, HTTPS)
      v
Azure Storage container (akamaidatastream1 / akamai-weblogs, ADLS Gen2, Private)
      |  BlobCreated
      v
Event Grid system topic  ->  Storage queue (+ DLQ)
      |  service principal (Blob Data Reader + Queue Data Contributor)
      v
CCF connector (poller)  ->  DCE + DCR transform  ->  AkamaiDataStreamWebLog_CL
```

Two credentials in the whole flow: the storage account access key (entered in Akamai)
and the connector service principal (created at Connect). No Akamai API credential is
used, because the connector reads from Azure Storage, not from Akamai.
