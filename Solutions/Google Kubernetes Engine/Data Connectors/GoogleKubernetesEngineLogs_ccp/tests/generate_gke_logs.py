"""Generate real lab GKE activity and sample Cloud Logging for Sentinel verification."""
import argparse
import json
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


ROUTES = {
    "cloudaudit.googleapis.com/activity": "GKEAudit",
    "cloudaudit.googleapis.com/data_access": "GKEAudit",
    "container.googleapis.com/cluster-autoscaler-visibility": "GKEAudit",
    "container.googleapis.com/apiserver": "GKEAPIServer",
    "container.googleapis.com/scheduler": "GKEScheduler",
    "container.googleapis.com/controller-manager": "GKEControllerManager",
    "container.googleapis.com/hpa-controller": "GKEHPADecision",
    "stdout": "GKEApplication",
    "stderr": "GKEApplication",
}
FIRST = 'coalesce(tobool(Operation["first"]), false)'
LAST = 'coalesce(tobool(Operation["last"]), false)'
AUDIT_STAGE_KQL = f'case({FIRST} and {LAST}, "BOTH", {FIRST}, "FIRST", {LAST}, "LAST", "NONE")'


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def command(*args, obj=None, capture=False):
    result = subprocess.run(args, input=json.dumps(obj) if obj is not None else None,
                            text=True, stdout=subprocess.PIPE if capture else None, check=True)
    return result.stdout.strip() if capture else None


def start(args):
    target = f"gke_{args.project}_{args.location}_{args.cluster}"
    if target not in command("kubectl", "config", "get-contexts", "-o", "name", capture=True).splitlines():
        raise SystemExit(f"Missing context {target}. Run gcloud container clusters get-credentials first.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", args.project):
        raise SystemExit("Expected a GCP project ID.")
    folder = args.out
    folder.mkdir(parents=True, exist_ok=False)
    ns = "sentinel-e2e-" + uuid.uuid4().hex[:12]
    state = dict(project=args.project, cluster=args.cluster, location=args.location,
                 namespace=ns, context=target, start=now(), end=None, namespaceUid=None)
    statefile = folder / "run.json"
    save(statefile, state)
    k = ["kubectl", "--context", target, "--request-timeout=30s"]
    print(f"Lab target: {target}; new namespace: {ns}; evidence: {folder}", flush=True)
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}
    made = json.loads(command(*k, "create", "-f", "-", "-o", "json", obj=namespace, capture=True))
    state["namespaceUid"] = made["metadata"]["uid"]
    save(statefile, state)
    try:
        def create(kind, api, name, **fields):
            command(*k, "-n", ns, "create", "-f", "-", obj={"apiVersion": api, "kind": kind,
                    "metadata": {"name": name, "namespace": ns}, **fields})

        create("ConfigMap", "v1", "probe", data={"message": ns})
        command(*k, "-n", ns, "get", "configmap", "probe")
        container = {"name": "writer", "image": args.image,
                     "command": ["sh", "-c", f"echo '{ns} stdout'; echo '{ns} stderr' >&2; sleep 3600"],
                     "resources": {"requests": {"cpu": "50m", "memory": "32Mi"},
                                   "limits": {"cpu": "100m", "memory": "64Mi"}}}
        labels = {"app": "writer"}
        create("Deployment", "apps/v1", "writer", spec={"replicas": 1, "selector": {"matchLabels": labels},
               "template": {"metadata": {"labels": labels}, "spec": {"automountServiceAccountToken": False,
                                                                     "containers": [container]}}})
        command(*k, "-n", ns, "rollout", "status", "deployment/writer", "--timeout=180s")
        command(*k, "-n", ns, "get", "pods")
        command(*k, "-n", ns, "logs", "deployment/writer", "--tail=2")
        create("HorizontalPodAutoscaler", "autoscaling/v2", "writer", spec={
            "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "writer"},
            "minReplicas": 2, "maxReplicas": 3, "metrics": [{"type": "Resource", "resource": {
                "name": "cpu", "target": {"type": "Utilization", "averageUtilization": 60}}}]})
        print(f"Leaving the HPA active for {args.minutes} minutes; no intentional node scale-up.", flush=True)
        time.sleep(args.minutes * 60)
        command(*k, "-n", ns, "get", "hpa,pods")
    finally:
        state["end"] = now()
        save(statefile, state)
        found = command(*k, "get", "namespace", ns, "-o", "jsonpath={.metadata.uid}", capture=True)
        if found != state["namespaceUid"]:
            raise RuntimeError("Namespace UID changed; refusing to clean it up.")
        command(*k, "delete", "namespace", ns, "--wait=false")


def fullnames(project):
    return {f"projects/{project}/logs/{quote(log_id, safe='')}": table for log_id, table in ROUTES.items()}


def operation_stage(table, record):
    if table != "GKEAudit":
        return "NONE"
    operation = record.get("operation") or {}
    first = operation.get("first") is True
    last = operation.get("last") is True
    return "BOTH" if first and last else "FIRST" if first else "LAST" if last else "NONE"


def verification(rows, start_time, end_time):
    expected = ",\n".join(", ".join(json.dumps(x) for x in row) for row in rows)
    streams = []
    for table in dict.fromkeys(ROUTES.values()):
        audit = table == "GKEAudit"
        stage = AUDIT_STAGE_KQL if audit else '"NONE"'
        streams.append(f'({table} | where TimeGenerated between (t0 .. t1) '
                       f'| project LogName={"logName" if audit else "LogName"}, '
                       f'InsertId, ActualTable="{table}", ActualStage={stage})')
    observed = ",\n".join(streams)
    return f"""let t0 = datetime({start_time}) - 2m;
let t1 = datetime({end_time}) + 2m;
let expected = datatable(LogName:string, InsertId:string, ExpectedTable:string, OperationStage:string)[
{expected}];
let observed = union
{observed};
expected
| join kind=leftouter observed on LogName, InsertId
| summarize Correct=countif(ActualTable == ExpectedTable and ActualStage == OperationStage),
            OtherStageRows=countif(ActualTable == ExpectedTable and ActualStage != OperationStage),
            Wrong=countif(isnotempty(ActualTable) and ActualTable != ExpectedTable)
            by LogName, InsertId, ExpectedTable, OperationStage
| extend Status=case(Wrong > 0, "WRONG_TABLE", Correct == 0, "MISSING",
                     Correct > 1, "DUPLICATE", "OK")
| order by Status asc, LogName asc, InsertId asc, OperationStage asc
"""


def collect(args):
    state = json.loads((args.out / "run.json").read_text(encoding="utf-8"))
    if not state.get("end"):
        raise SystemExit("This run has no end timestamp. Inspect the run before collecting.")
    output = args.out / ("capture-" + uuid.uuid4().hex[:8])
    output.mkdir()
    found, rows = {}, []
    for logname, table in fullnames(state["project"]).items():
        log_id = logname.rsplit("/", 1)[-1]
        terms = [f'logName={json.dumps(logname)}', f'timestamp >= "{state["start"]}"',
                 f'timestamp < "{state["end"]}"',
                 f'resource.labels.cluster_name={json.dumps(state["cluster"])}',
                 f'resource.labels.location={json.dumps(state["location"])}']
        namespace = json.dumps(state["namespace"])
        if log_id in ("stdout", "stderr"):
            terms += [f'resource.labels.namespace_name={namespace}', f'textPayload:{namespace}']
        if table == "GKEAudit":
            terms += ['resource.type="k8s_cluster"']
        if log_id.startswith("cloudaudit."):
            terms += ['protoPayload.serviceName="k8s.io"', f'protoPayload.resourceName:{namespace}']
        records = json.loads(command("gcloud", "logging", "read", " AND ".join(terms),
                             f'--project={state["project"]}', f"--limit={args.samples}",
                             "--order=asc", "--format=json(insertId,logName,operation)", capture=True))
        samples = set()
        for record in records:
            if not record.get("insertId") or record.get("logName") != logname:
                raise ValueError(f"Unusable source identity for {log_id}; do not infer a pass.")
            samples.add((record["insertId"], operation_stage(table, record)))
        rows.extend((logname, iid, table, stage) for iid, stage in sorted(samples))
        found[log_id] = len(samples)
        print(f'{log_id}: {len(samples)} source samples -> {table}', flush=True)
    save(output / "coverage.json", found)
    save(output / "expected.json", rows)
    if rows:
        (output / "verify.kql").write_text(verification(rows, state["start"], state["end"]), encoding="utf-8")
    print(f"Evidence: {output}. Source coverage: {sum(bool(v) for v in found.values())}/{len(ROUTES)}.")
    return 0 if all(found.values()) else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    gen = sub.add_parser("generate", help="Creates then deletes a dedicated namespace in the specified lab cluster")
    for name in ("project", "cluster", "location"):
        gen.add_argument("--" + name, required=True)
    gen.add_argument("--out", type=Path, required=True, help="New local directory for this run")
    gen.add_argument("--image", default="busybox:1.36.1", help="Lab-approved image providing sh and sleep")
    gen.add_argument("--minutes", type=int, choices=range(2, 31), default=8, metavar="2..30")
    cap = sub.add_parser("collect", help="Read-only Cloud Logging sample for a completed run")
    cap.add_argument("--out", type=Path, required=True)
    cap.add_argument("--samples", type=int, choices=range(1, 26), default=5, metavar="1..25")
    args = parser.parse_args()
    raise SystemExit((start if args.action == "generate" else collect)(args))
