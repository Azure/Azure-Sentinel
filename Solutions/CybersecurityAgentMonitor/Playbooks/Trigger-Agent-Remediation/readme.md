# Trigger Agent Remediation playbook

Deploy the ARM template only after the customer has implemented the Entra-protected adapter routes, configured the workflow managed identity's API permissions, reviewed the Sentinel automation rule, and verified the approval gate. The Logic App is disabled by default. It invokes triage first and requests approval only when the adapter reports `requiresApproval: true`; it never executes remediation itself.
