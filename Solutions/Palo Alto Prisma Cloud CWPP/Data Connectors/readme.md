# Prisma API Key Generation using service account 

Step1:- Login to the Prisma console portal

![Prisma_console_portal](Images/console_portal.png)

Step2: - Go to settings tab 

![Setting](Images/setting.png)

Step3: - Click on Access control

![access_control](Images/access_control.png)

Step4: - Click on Add option and select service account as shown below

![add_option](Images/add_option.png)

Step5: - Provide the service account name and assign a role

![New_Service_account](Images/New_Service_account.png)

Step6: - Provide Access Key Name as per your convenience

![Accesskey_details](Images/Accesskey_details.png)

Step7: - Click on Save and create which will provide you the Access key ID and Secret Key

![Accesskey_results](Images/Accesskey_results.png)

Step 8: - Use Access Key ID as username and Secret Key as password on the Data connector page

## Multiple Prisma Cloud Compute connections

On the connector page, select **Add Connection** and enter a unique **Connection Name**,
the **Console URL (without https://)**, the Prisma Access Key, and its Secret.
Repeat for each console. Use the Connections grid to view or delete individual connections.

All connections write to `PrismaCloudCompute_CL`. The `PrismaCloudDomain` column identifies
the console hostname without its scheme or path.

When replacing an existing single-instance connection, disconnect it before adding its
replacement to avoid duplicate collection. Re-enter the console credentials and use a
unique connection name. Changing the connection name creates a new connection and does
not preserve the previous polling checkpoint.