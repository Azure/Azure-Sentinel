# Standalone Defender XDR Workbooks

This folder contains standalone Microsoft Defender XDR workbooks (outside of `Solutions/`).

Legacy Microsoft Sentinel standalone workbooks remain at the root of [`Workbooks/`](../) to avoid breaking existing gallery sync, metadata, and links.

## Folder Structure

Organize standalone XDR workbooks by product or category under `Workbooks/XDR Workbooks/`:

```text
Workbooks/
└── XDR Workbooks/
    ├── README.md
    └── <Product or Category>/
        └── <WorkbookName>.json
```

For example: `Workbooks/XDR Workbooks/Microsoft Defender for Endpoint/MicrosoftDefenderForEndPoint.json`.

## Format

Workbooks in this folder follow the Authored Defender XDR Workbook schema (`Tools/SentinelToXDRMigration/schema/xdr-workbook.schema.json`):

- `"version": "Notebook/1.0"`
- Queries use `"queryType": "advancedHunting"`
- `xdrMetadata` with unique `contentId` and `instanceId` GUIDs, `version` (`3.x.y`), `schemaVersion` (`1.0.0`), and `displayName`
- `contentProvenance` using `"format": "public-workbook-v1"` with `origin`, `requiredWorkloads`, `requiredDataConnectors`, and `requiredWorkspaceFunctions`
