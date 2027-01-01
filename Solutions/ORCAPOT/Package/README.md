# Package/ — generated, do not hand-edit

This folder holds the **generated** Content Hub solution package. You do **not**
author these files — Microsoft's Sentinel solution packaging tool produces them
from the components listed in [`../Data/Solution_ORCAPOT.json`](../Data/Solution_ORCAPOT.json)
plus [`../SolutionMetadata.json`](../SolutionMetadata.json).

## What the tool generates here

- `mainTemplate.json` — the ARM template that deploys every content item
  (data connector, analytics rule, playbook) as a Content Hub solution.
- `createUiDefinition.json` — the wizard shown when a user installs the
  solution from Content Hub.
- `<Version>.zip` — the packaged solution artifact.

## How to generate it (owner / build step)

From a clone of the [`Azure-Sentinel`](https://github.com/Azure/Azure-Sentinel)
repo with this solution placed at `Solutions/ORCAPOT/`:

```powershell
# From the repo root, using the V3 packaging tool
pwsh ./Tools/Create-Azure-Sentinel-Solution/V3/createSolutionV3.ps1
# (point it at Solutions/ORCAPOT/Data/Solution_ORCAPOT.json; set BasePath in that
#  data file to the absolute path of Solutions/ORCAPOT on your machine first)
```

The tool reads the `Data/Solution_ORCAPOT.json` data file, pulls in each listed
component, and writes `mainTemplate.json` + `createUiDefinition.json` into this
`Package/` folder. Commit the generated output alongside the source in the PR.

> Use whichever packaging-tool version the Azure-Sentinel repo currently
> documents; the script path/name is updated periodically. Check the repo's
> `.github` contribution docs at contribution time.

Everything under `Package/` is overwritten on each run, so never edit it by hand —
change the source component or the data file and regenerate.
