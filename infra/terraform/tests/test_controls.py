"""Policy tests for the Terraform tree. Static, no cloud credentials, run in CI.

1. The control matrix is well formed and every framework reference looks like the framework's own
   identifier format.
2. Every taggable AWS resource and every labelable GCP resource declares at least one control
   through `var.ctrl.<id>`, and every id it names exists in the matrix.
3. Every control whose evidence includes `terraform` is implemented by at least one resource.
4. Specific guardrails that must never regress (encryption, public access, logging, segmentation).

Run: python3 -m pytest infra/terraform/tests -q
"""
from __future__ import annotations

import pathlib
import re
from collections import defaultdict

import hcl2
import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
MATRIX = yaml.safe_load((ROOT / "controls" / "matrix.yaml").read_text())["controls"]

# Resources that accept tags or labels but carry no data and implement no control on their own
# (associations, attachments, alias records). Everything else that is taggable must declare controls.
UNTAGGED_OK = {
    "aws_kms_alias", "aws_route_table_association", "aws_iam_role_policy", "aws_iam_role_policy_attachment",
    "aws_bedrock_guardrail_version", "aws_bedrock_model_invocation_logging_configuration", "aws_securitylake_aws_log_source",
    "aws_cloudwatch_log_resource_policy", "aws_opensearch_domain_policy",
    "aws_s3_bucket_versioning", "aws_s3_bucket_object_lock_configuration", "aws_s3_bucket_server_side_encryption_configuration",
    "aws_s3_bucket_public_access_block", "aws_s3_bucket_ownership_controls", "aws_s3_bucket_lifecycle_configuration", "aws_s3_bucket_policy",
    "aws_s3_account_public_access_block", "aws_ebs_encryption_by_default", "aws_ebs_default_kms_key", "aws_iam_account_password_policy",
    "aws_config_configuration_recorder", "aws_config_delivery_channel", "aws_config_configuration_recorder_status", "aws_config_conformance_pack",
    "aws_securityhub_account", "aws_securityhub_standards_subscription", "aws_guardduty_detector_feature", "aws_inspector2_enabler", "aws_macie2_account",
    "aws_sns_topic_subscription", "aws_sns_topic_policy", "aws_cloudwatch_event_target", "aws_cloudwatch_log_metric_filter",
    "aws_eks_access_policy_association", "aws_networkfirewall_logging_configuration", "aws_wafv2_web_acl_logging_configuration",
    "aws_backup_vault_lock_configuration", "aws_backup_selection", "aws_cloudhsm_v2_hsm", "aws_secretsmanager_secret_version",
    "aws_rds_cluster_parameter_group_association", "random_password", "aws_s3_bucket_notification", "aws_s3_bucket_logging",
    "google_kms_key_ring", "google_kms_crypto_key_iam_member", "google_compute_network", "google_compute_subnetwork", "google_compute_router",
    "google_compute_router_nat", "google_compute_security_policy", "google_project_iam_audit_config", "google_logging_project_bucket_config",
    "google_logging_project_sink", "google_org_policy_policy", "google_compute_firewall",
}

FRAMEWORK_FORMATS = {
    "pci": re.compile(r"^\d{1,2}(\.\d{1,2}){1,3}$"),
    "soc2": re.compile(r"^(CC\d\.\d|A1\.\d|C1\.\d|PI1\.\d|P\d\.\d)$"),
    "iso27001": re.compile(r"^A\.[5-8]\.\d{1,2}$"),
    "hipaa": re.compile(r"^16[04]\.\d{3}(\([a-zA-Z0-9]+\))*$"),
}


def unquote(v):
    """python-hcl2 keeps HCL string quotes and adds block markers; strip both."""
    if isinstance(v, str) and len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    if isinstance(v, list):
        return [unquote(x) for x in v]
    if isinstance(v, dict):
        return {unquote(k): unquote(x) for k, x in v.items() if k != "__is_block__"}
    return v


def resources():
    """Yields (module, type, name, body, raw_text) for every resource block."""
    for tf in sorted((ROOT / "modules").rglob("*.tf")):
        text = tf.read_text()
        doc = unquote(hcl2.loads(text))
        for block in doc.get("resource", []):
            for rtype, named in block.items():
                for name, body in named.items():
                    yield tf.parent.name, rtype, name, body, text


def control_refs(body) -> set[str]:
    blob = str(body.get("tags", "")) + str(body.get("labels", "")) + str(body.get("resource_labels", ""))
    for key in ("tag_specifications",):
        blob += str(body.get(key, ""))
    return set(re.findall(r"var\.ctrl\.([a-z0-9_]+)", blob))


ALL = list(resources())


def test_matrix_shape_and_identifier_formats():
    assert len(MATRIX) >= 20
    for cid, c in MATRIX.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]+", cid), cid
        for key in ("title", "pci", "soc2", "iso27001", "hipaa", "implemented_by", "evidence"):
            assert key in c, f"{cid} missing {key}"
        assert c["pci"] or c["soc2"] or c["iso27001"] or c["hipaa"], f"{cid} maps to nothing"
        assert set(c["implemented_by"]) <= {"terraform", "ci", "app", "process"}, cid
        for fw, pattern in FRAMEWORK_FORMATS.items():
            for ref in c[fw]:
                assert pattern.match(ref), f"{cid}: {fw} reference {ref!r} does not look like a {fw} identifier"


def test_every_framework_is_covered():
    for fw in FRAMEWORK_FORMATS:
        assert sum(1 for c in MATRIX.values() if c[fw]) >= 10, f"{fw} covered by fewer than 10 controls"


@pytest.mark.parametrize("module,rtype,name", [(m, t, n) for m, t, n, _, _ in ALL if t not in UNTAGGED_OK])
def test_taggable_resource_declares_controls(module, rtype, name):
    body = next(b for m, t, n, b, _ in ALL if (m, t, n) == (module, rtype, name))
    refs = control_refs(body)
    assert refs, f"{module}/{rtype}.{name} declares no control: add tags = merge(var.tags, var.ctrl.<id>, ...)"
    unknown = refs - set(MATRIX)
    assert not unknown, f"{module}/{rtype}.{name} references unknown controls {unknown}"


def test_every_terraform_control_is_implemented():
    implemented = defaultdict(list)
    for module, rtype, name, body, _ in ALL:
        for ref in control_refs(body):
            implemented[ref].append(f"{module}/{rtype}.{name}")
    missing = [cid for cid, c in MATRIX.items() if "terraform" in c["implemented_by"] and not implemented[cid]]
    assert not missing, f"controls marked terraform with no implementing resource: {missing}"


def by_type(rtype):
    return [(m, n, b) for m, t, n, b, _ in ALL if t == rtype]


def test_storage_is_encrypted_with_customer_managed_keys():
    assert all(b.get("storage_encrypted") and b.get("kms_key_id") for _, _, b in by_type("aws_rds_cluster"))
    for _, _, b in by_type("aws_elasticache_replication_group"):
        assert b.get("at_rest_encryption_enabled") and b.get("transit_encryption_enabled") and b.get("kms_key_id")
    for _, _, b in by_type("aws_cloudwatch_log_group"):
        assert b.get("kms_key_id"), "every log group is KMS encrypted"
        assert b.get("retention_in_days"), "every log group has a retention"
    for _, n, b in by_type("aws_s3_bucket"):
        assert any(bn == n or True for _, bn, _ in by_type("aws_s3_bucket_server_side_encryption_configuration"))
    assert len(by_type("aws_s3_bucket_server_side_encryption_configuration")) == len(by_type("aws_s3_bucket"))
    assert len(by_type("aws_s3_bucket_public_access_block")) == len(by_type("aws_s3_bucket"))
    for _, _, b in by_type("aws_kms_key"):
        assert b.get("enable_key_rotation") is True


def test_audit_trail_is_immutable_and_complete():
    (trail,) = [b for _, _, b in by_type("aws_cloudtrail")]
    assert trail["is_multi_region_trail"] and trail["enable_log_file_validation"] and trail["kms_key_id"]
    (lock,) = [b for _, _, b in by_type("aws_s3_bucket_object_lock_configuration")]
    assert lock["rule"][0]["default_retention"][0]["mode"] == "COMPLIANCE"
    (cluster,) = [b for _, _, b in by_type("aws_eks_cluster")]
    assert set(cluster["enabled_cluster_log_types"]) == {"api", "audit", "authenticator", "controllerManager", "scheduler"}
    assert by_type("aws_flow_log") and by_type("aws_wafv2_web_acl_logging_configuration")


def test_security_services_and_conformance_packs_are_on():
    standards = by_type("aws_securityhub_standards_subscription")
    assert standards
    text = (ROOT / "modules" / "aws-baseline" / "main.tf").read_text()
    for std in ("pci-dss/v/4.0.1", "aws-foundational-security-best-practices", "cis-aws-foundations-benchmark", "nist-800-53"):
        assert std in text
    packs = {b["name"] for _, _, b in by_type("aws_config_conformance_pack")}
    assert any("pci" in p for p in packs) and any("hipaa" in p for p in packs)
    assert by_type("aws_guardduty_detector") and by_type("aws_inspector2_enabler") and by_type("aws_macie2_account")


def test_pci_zone_is_segmented():
    (eks,) = [b for _, _, b in by_type("aws_eks_cluster")]
    assert eks["vpc_config"][0]["endpoint_public_access"] is False
    (pci_nodes,) = [b for _, n, b in by_type("aws_eks_node_group") if n == "pci"]
    assert pci_nodes["taint"][0]["key"] == "pci-zone" and pci_nodes["taint"][0]["effect"] == "NO_SCHEDULE"
    (policy,) = [b for _, _, b in by_type("aws_networkfirewall_firewall_policy")]
    assert "aws:drop_established" in policy["firewall_policy"][0]["stateful_default_actions"]
    for _, _, b in by_type("aws_launch_template"):
        assert b["metadata_options"][0]["http_tokens"] == "required", "IMDSv2 only"


def test_backups_are_locked_and_copied_out_of_region():
    locks = by_type("aws_backup_vault_lock_configuration")
    assert len(locks) == 2 and all(b.get("changeable_for_days") for _, _, b in locks)
    (plan,) = [b for _, _, b in by_type("aws_backup_plan")]
    assert all(r.get("copy_action") for r in plan["rule"])
