import json
import re
import unittest
from pathlib import Path
from urllib.parse import unquote


TERRAFORM_DIRECTORY = Path(__file__).parents[1] / "Terraform"
COMMERCIAL = "sentinel_resources_creation"
GOVERNMENT = "sentinel_resources_creation_gov"
SCRIPTS = {
    "nat": ("GCPCloudNATLogsSetup", "GCPCloudNATLogsSetup.tf"),
    "iam": ("GCPIAMCCPLogsSetup", "GCPIAMLOGS.tf"),
    "vpc": ("GCPVPCFlowLogsSetup", "GCPVPCFlowLogSetup.tf"),
    "firewall": ("GCPFirewallLogsSetup", "GCPFirewallLogSetup.tf"),
    "gke": ("GoogleKubernetesEngineLogsSetup", "GoogleKubernetesEngineLogSetup.tf"),
}
TOKEN = re.compile(r'\s*("(?:\\.|[^"\\])*"|=~|[():=]|[A-Za-z_][A-Za-z0-9_.]*)')


def sink_filters(path):
    text = path.read_text(encoding="utf-8-sig")
    locals_by_name = dict(re.findall(
        r"(\w+)\s*=\s*<<-?EOT\r?\n(.*?)^\s*EOT\s*$",
        text, re.MULTILINE | re.DOTALL,
    ))
    filters = []
    for block in re.findall(
        r'resource "google_logging_(?:project|organization)_sink" "[^"]+" \{(.*?)^\}',
        text, re.MULTILINE | re.DOTALL,
    ):
        local = re.search(r"^\s*filter\s*=\s*local\.(\w+)\s*$", block, re.MULTILINE)
        if local:
            filters.append(locals_by_name[local.group(1)])
            continue
        heredoc = re.search(
            r"^\s*filter\s*=\s*<<-?EOT\r?\n(.*?)^\s*EOT\s*$",
            block, re.MULTILINE | re.DOTALL,
        )
        if heredoc:
            filters.append(heredoc.group(1))
            continue
        literal = re.search(r'^\s*filter\s*=\s*("(?:\\.|[^"\\])*")', block, re.MULTILINE)
        if not literal:
            raise ValueError(f"Unsupported sink filter assignment in {path}")
        filters.append(json.loads(literal.group(1)))
    if len(filters) != 2:
        raise ValueError(f"Expected project and organization sink filters in {path}")
    return filters


def matches(expression, entry):
    """Evaluate only the Logging syntax used here; this is not Google API validation."""
    tokens = []
    remaining = expression.strip()
    while remaining:
        match = TOKEN.match(remaining)
        if not match:
            raise ValueError(f"Unsupported filter syntax: {remaining}")
        tokens.append(match.group(1))
        remaining = remaining[match.end():].lstrip()
    position = 0

    def consume(expected=None):
        nonlocal position
        token = tokens[position]
        if expected is not None and token != expected:
            raise ValueError(f"Expected {expected}, found {token}")
        position += 1
        return token

    def atom(compare=None):
        token = consume()
        if token == "(":
            value = conjunction(compare)
            consume(")")
            return value
        if compare is not None:
            return compare(json.loads(token) if token.startswith('"') else token)
        if token == "log_id":
            consume("(")
            log_id = json.loads(consume())
            consume(")")
            return unquote(entry.get("logName", "").split("/logs/")[-1]) == log_id
        value = entry
        for component in token.split("."):
            value = value.get(component) if isinstance(value, dict) else None
        operator = consume()
        if operator not in ("=", ":", "=~"):
            raise ValueError(f"Unsupported comparison operator: {operator}")

        def compare_value(expected):
            if value is None:
                return False
            if operator == "=":
                return value == expected
            if operator == ":":
                return expected in value
            return re.search(expected, value) is not None

        return atom(compare_value)

    # Cloud Logging gives OR higher precedence than AND.
    def disjunction(compare=None):
        value = atom(compare)
        while position < len(tokens) and tokens[position] == "OR":
            consume("OR")
            other = atom(compare)
            value = value or other
        return value

    def conjunction(compare=None):
        value = disjunction(compare)
        while position < len(tokens) and tokens[position] == "AND":
            consume("AND")
            other = disjunction(compare)
            value = value and other
        return value

    result = conjunction()
    if position != len(tokens):
        raise ValueError(f"Unconsumed tokens: {tokens[position:]}")
    return result


def log_entry(log_id, resource_type, service=None, method=None, owner="projects/test-project"):
    entry = {
        "logName": f"{owner}/logs/{log_id.replace('/', '%2F')}",
        "resource": {"type": resource_type},
    }
    if service is not None:
        entry["protoPayload"] = {"serviceName": service}
        if method is not None:
            entry["protoPayload"]["methodName"] = method
    return entry


class SinkFilterTests(unittest.TestCase):
    def assert_selection(self, connector, cases):
        folder, filename = SCRIPTS[connector]
        clouds = (COMMERCIAL, GOVERNMENT) if connector in ("nat", "iam") else (COMMERCIAL,)
        for cloud in clouds:
            expressions = sink_filters(TERRAFORM_DIRECTORY / cloud / folder / filename)
            for scope, expression in zip(("project", "organization"), expressions):
                for description, entry, expected in cases:
                    with self.subTest(connector=connector, cloud=cloud, scope=scope, case=description):
                        self.assertEqual(matches(expression, entry), expected)

    def test_nat_routes_full_log_names_and_preserves_router_audit(self):
        self.assert_selection("nat", [
            ("translation", log_entry("compute.googleapis.com/nat_flows", "nat_gateway"), True),
            ("other project", log_entry("compute.googleapis.com/nat_flows", "nat_gateway", owner="projects/other-project"), True),
            ("allocation error", {**log_entry("compute.googleapis.com/nat_flows", "nat_gateway"), "jsonPayload": {"allocation_status": "DROPPED"}}, True),
            ("router audit", log_entry("cloudaudit.googleapis.com/activity", "gce_router", "compute.googleapis.com", "v1.compute.routers.patch"), True),
            ("wrong resource", log_entry("compute.googleapis.com/nat_flows", "gce_instance"), False),
            ("unrelated compute audit", log_entry("cloudaudit.googleapis.com/activity", "gce_instance", "compute.googleapis.com", "v1.compute.instances.insert"), False),
            ("custom suffix", log_entry("custom/nat_flows", "nat_gateway"), False),
        ])

    def test_iam_selects_audit_ids_without_restricting_service(self):
        cases = [
            (f"{service}/{category}", log_entry(f"cloudaudit.googleapis.com/{category}", "audited_resource", service), True)
            for service in ("iam.googleapis.com", "iamcredentials.googleapis.com", "sts.googleapis.com", "compute.googleapis.com", None)
            for category in ("activity", "data_access", "system_event", "policy")
        ]
        cases += [
            ("non-audit log", log_entry("custom/activity", "audited_resource", "iam.googleapis.com"), False),
            ("non-audit log without service", log_entry("custom/activity", "audited_resource"), False),
            ("access transparency outside allowlist", log_entry("cloudaudit.googleapis.com/access_transparency", "project"), False),
        ]
        self.assert_selection("iam", cases)

    def test_vpc_routes_each_producer_only_with_its_resource(self):
        legacy = "compute.googleapis.com/vpc_flows"
        current = "networkmanagement.googleapis.com/vpc_flows"
        self.assert_selection("vpc", [
            ("legacy subnet", log_entry(legacy, "gce_subnetwork"), True),
            ("network management", log_entry(current, "vpc_flow_logs_config"), True),
            ("wrong legacy resource", log_entry(legacy, "vpc_flow_logs_config"), False),
            ("wrong current resource", log_entry(current, "gce_subnetwork"), False),
            ("unrelated subnet log", log_entry("compute.googleapis.com/firewall", "gce_subnetwork"), False),
        ])

    def test_firewall_selects_network_and_endpoint_log_pairs(self):
        endpoint = "networksecurity.googleapis.com/FirewallEndpoint"
        self.assert_selection("firewall", [
            ("firewall", log_entry("compute.googleapis.com/firewall", "gce_subnetwork"), True),
            ("endpoint threat", log_entry("networksecurity.googleapis.com/firewall_threat", endpoint), True),
            ("endpoint URL filter", log_entry("networksecurity.googleapis.com/firewall_url_filter", endpoint), True),
            ("custom firewall", log_entry("custom/firewall", "gce_subnetwork"), False),
            ("firewall suffix", log_entry("compute.googleapis.com/firewall_extra", "gce_subnetwork"), False),
            ("wrong resource", log_entry("compute.googleapis.com/firewall", "gce_instance"), False),
            ("VPC log on endpoint", log_entry("compute.googleapis.com/firewall", endpoint), False),
            ("threat log on subnet", log_entry("networksecurity.googleapis.com/firewall_threat", "gce_subnetwork"), False),
            ("URL log on subnet", log_entry("networksecurity.googleapis.com/firewall_url_filter", "gce_subnetwork"), False),
            ("wrong endpoint", log_entry("networksecurity.googleapis.com/firewall_threat", "gce_instance"), False),
            ("custom endpoint log", log_entry("custom/firewall_threat", endpoint), False),
            ("threat suffix", log_entry("networksecurity.googleapis.com/firewall_threat_extra", endpoint), False),
            ("URL suffix", log_entry("networksecurity.googleapis.com/firewall_url_filter_extra", endpoint), False),
        ])

    def test_gke_routes_supported_families_without_other_product_logs(self):
        cases = [
            ("kubernetes audit", log_entry("cloudaudit.googleapis.com/activity", "k8s_cluster", "k8s.io"), True),
            ("management audit", log_entry("cloudaudit.googleapis.com/activity", "gke_cluster", "container.googleapis.com"), True),
            ("node pool audit", log_entry("cloudaudit.googleapis.com/data_access", "gke_nodepool", "container.googleapis.com"), True),
            ("autoscaler", log_entry("container.googleapis.com/cluster-autoscaler-visibility", "k8s_cluster"), True),
            ("unsupported events", log_entry("events", "k8s_cluster"), False),
            ("unsupported system audit", log_entry("cloudaudit.googleapis.com/system_event", "k8s_cluster", "k8s.io"), False),
            ("unrelated cluster audit", log_entry("cloudaudit.googleapis.com/activity", "k8s_cluster", "other.googleapis.com"), False),
            ("Cloud Run output", log_entry("run.googleapis.com/stdout", "cloud_run_revision"), False),
            ("non-GKE output", log_entry("stdout", "gce_instance"), False),
            ("custom container suffix", log_entry("custom/stdout", "k8s_container"), False),
            ("custom control suffix", log_entry("custom/apiserver", "k8s_control_plane_component"), False),
            ("wrong control resource", log_entry("container.googleapis.com/apiserver", "gce_instance"), False),
        ]
        cases += [
            (component, log_entry(f"container.googleapis.com/{component}", "k8s_control_plane_component"), True)
            for component in ("apiserver", "scheduler", "controller-manager", "hpa-controller")
        ]
        cases += [(stream, log_entry(stream, "k8s_container"), True) for stream in ("stdout", "stderr")]
        self.assert_selection("gke", cases)


if __name__ == "__main__":
    unittest.main()
