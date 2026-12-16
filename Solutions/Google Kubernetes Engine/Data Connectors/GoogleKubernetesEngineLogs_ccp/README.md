# Test the GKE logs connector

Use a non-production cluster and workspace. Complete the [connector and Google Cloud setup](../../README.md#prepare-a-test-deployment) first. In particular, enable **Admin Read** and **Data Read** for **Kubernetes Engine API**, grant the Cloud Logging reader **Private Logs Viewer** or access to a suitable log view, and enable the required cluster logging components. The **node** autoscaler supplies autoscaler visibility logs; use an autoscaled lab cluster without forcing node scale-up.

## 1. Generate real logs

Run the following in Google Cloud Shell with Python 3, `gcloud`, and `kubectl`. Start in this connector directory (`GoogleKubernetesEngineLogs_ccp`) in your checkout, or upload the files from [`tests/`](tests/) to a `tests` folder in Cloud Shell and start in its parent. The test identity needs Kubernetes permission to create/delete a test namespace and manage its workload.

```bash
PROJECT='your-gcp-project'
gcloud container clusters list --project="$PROJECT" --format='table(name,location,status)'
CLUSTER='your-lab-cluster'
LOCATION='your-cluster-region-or-zone'
gcloud container clusters get-credentials "$CLUSTER" --location="$LOCATION" --project="$PROJECT"
kubectl config current-context  # Expect gke_<project>_<location>_<cluster>
kubectl auth can-i create namespaces
gcloud container clusters describe "$CLUSTER" --location="$LOCATION" --project="$PROJECT" \
  --format='yaml(loggingConfig,nodePools.autoscaling)'

RUN="$HOME/gke-e2e-$(date -u +%Y%m%dT%H%M%SZ)"
python3 tests/generate_gke_logs.py generate \
  --project "$PROJECT" --cluster "$CLUSTER" --location "$LOCATION" \
  --out "$RUN" --minutes 8
```

The script creates a disposable namespace, performs Kubernetes reads and writes, emits stdout/stderr from a small workload, and exercises an HPA. It requests cleanup of that namespace on exit after checking its UID. If interrupted, use `run.json` to verify the context, namespace, and UID before cleaning up only that namespace. If needed, use `--image` to select an approved image with `sh` and `sleep`.

## 2. Verify sampled delivery and routing

After allowing a few minutes for Cloud Logging and Sentinel ingestion, run:

```bash
python3 tests/generate_gke_logs.py collect --out "$RUN" --samples 5
CAPTURE=$(ls -td "$RUN"/capture-* | head -1)
cat "$CAPTURE/verify.kql"
```

The collector checks nine log names: Admin Activity, Data Access, and autoscaler visibility go to `GKEAudit`; API server, scheduler, controller manager, and HPA go to their respective tables; stdout and stderr go to `GKEApplication`. `9/9` means all source types were observed. If a category has zero source samples, it is **untested**, not a Sentinel loss finding. For Data Access, check audit settings, reader access, and the Cloud Logging query scope. Rerun `collect` on the same `$RUN` for late-visible records, or generate a new run after changing logging settings.

Paste `verify.kql` into **Log Analytics > Logs** in the connected workspace, with the time picker covering the run. Expect `OK` for each sampled entry. The query checks the log name, `InsertId`, destination table, and audit operation stage; it uses lowercase `logName` for `GKEAudit`. Recheck `MISSING` after ingestion has settled and investigate any `WRONG_TABLE`. For an audit row reported missing, an ID-only lookup can distinguish an absent row from a row with an empty or different `logName`.

If `verify.kql` reports `DUPLICATE`, use [`tests/inspect_duplicate.kql`](tests/inspect_duplicate.kql) with that result's ID and run window to compare the event timestamps, ingestion times, and operation fields; **Kubernetes can emit distinct first and last audit entries with the same `InsertId`, so matching on ID alone can produce a false duplicate.** The current verifier separates those stages and still flags repeated copies of a sampled stage. Keep the original result and confirm whether the rows are distinct before calling them duplicate deliveries.

## 3. Check the full test window for loss and extra copies

The sample query alone cannot establish that all records in a window arrived. After the run has settled, compare the complete **visible** Cloud Logging window against all six destination tables:

```bash
CHECK="${RUN}-reconcile"
python3 tests/reconcile_gke_logs.py prepare --run "$RUN/run.json" --out "$CHECK"
cat "$CHECK/sentinel.kql"
```

Run `sentinel.kql` in the same workspace with the time picker covering the test window. Export the entire results grid as CSV (including the `control` row), upload it to Cloud Shell as `$CHECK/sentinel.csv`, then run:

```bash
python3 tests/reconcile_gke_logs.py compare --dir "$CHECK" --result "$CHECK/sentinel.csv"
```

Pass criteria: all nine source log names are present and the comparator reports `MATCH` with no missing, wrong-table, or excess rows. Keep `source.json`, the LA export, and the differences CSV as evidence. The source capture has a size cap and the LA export is checked for truncation. An apparent LA-only or extra row can also come from a Cloud Logging query that hides same-timestamp duplicates; confirm the source operation fields or compare with raw exports from a separate observer subscription created before the test. **Never pull from the connector's own subscription.** The result is limited to this cluster, time window, and the logs visible to the reader; it is not an exactly-once guarantee.
