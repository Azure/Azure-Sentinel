# ANTI-ARTEX: Revoke application secret

Run it from an incident of the rule **New secret or certificate on an application or service principal** or **New application credential used from a new network**. It acts only on incidents of its workspace and on alerts of those rules (parameter CredentialRuleIds). For each it reads the object id, type and key id from the custom details, checks that they are GUIDs, reads the object with Microsoft Graph and calls [application removePassword](https://learn.microsoft.com/en-us/graph/api/application-removepassword) or [servicePrincipal removePassword](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-removepassword) only if that key id is one of its secrets. Every alert of an incident of its workspace gets a line in the incident comment; a payload it does not understand is commented and fails the run, and an incident of another workspace fails the run without a comment. It never deletes an application; certificates are reported and left for you.

Removing a secret does not revoke tokens already issued: an app-only access token is valid for 60 to 90 minutes by default ([Secure app identities](https://learn.microsoft.com/en-us/security/saf/scenarios/minimize-damage/ai-enabled-attacks-secure-app-identities)). The playbook was not run in a tenant.

## Steps

1. Installing the solution only stores this template; create a playbook from it: the Logic App is created disabled and with no role.
2. Give its managed identity Microsoft Sentinel Responder on the workspace resource group, so it can comment on incidents.
3. Grant the Microsoft Graph application permission: Application.ReadWrite.OwnedBy and add the identity as owner of the applications it may act on, or Application.ReadWrite.All for every application (https://learn.microsoft.com/en-us/graph/permissions-reference#applicationreadwriteownedby).
4. Allow Microsoft Sentinel to run playbooks of this resource group (Settings > Playbook permissions gives its service account Microsoft Sentinel Automation Contributor). The analyst needs Microsoft Sentinel Responder and Microsoft Sentinel Playbook Operator.
5. Enable the Logic App and run it from the incident (Run playbook), after checking that the secret is not the one a legitimate rotation just created.
