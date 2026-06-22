"""Per-component pre-upgrade checklists and rollback plans.

These are practical, type-specific guidance generated from the resource kind /
tool name and the upgrade shape (major vs minor, multi-AZ, …). They are
deliberately conservative defaults — always reconcile with the linked release
notes before acting.
"""

from __future__ import annotations

from .models import ResourceSpec

# --- generic steps applied to every upgrade ----------------------------------

_PRE_GENERIC = [
    "Review the changelog and breaking-change signals above for this upgrade path.",
    "Take (or confirm) a recent backup/snapshot and verify you can restore it.",
    "Reproduce and validate the upgrade in a non-production environment first.",
    "Schedule a maintenance window and notify stakeholders / on-call.",
]
_ROLLBACK_GENERIC = [
    "Define success checks up front; if they fail, roll back before the maintenance window closes.",
]

# --- per resource-kind / tool-name guidance ----------------------------------

_PRE: dict[str, list[str]] = {
    "rds": [
        "Create a manual DB snapshot immediately before upgrading (a clean restore point).",
        "Clone from a snapshot and rehearse the upgrade end-to-end on the clone.",
        "Create a parameter/option group for the target version and review changed/removed params.",
        "Check extension, driver and application compatibility with the target engine version.",
    ],
    "elasticache": [
        "Ensure the cluster has replicas so the engine upgrade can fail over with minimal disruption.",
        "Review parameter-group changes for the target engine version.",
        "Schedule during low traffic; the upgrade reboots nodes one at a time.",
    ],
    "eks": [
        "Upgrade one minor at a time: control plane → managed node groups → add-ons. Never skip minors.",
        "Scan for deprecated/removed APIs (e.g. pluto / kubent) and migrate manifests first.",
        "Confirm add-on (VPC CNI, CoreDNS, kube-proxy) and controller compatibility with the target.",
        "Verify PodDisruptionBudgets and surge settings let nodes roll without downtime.",
    ],
    "karpenter": [
        "Read the Karpenter upgrade guide for this version; CRDs often must be applied separately.",
        "Back up NodePool / EC2NodeClass CRDs and check for renamed or removed fields.",
        "Apply any new IAM controller-policy permissions the version requires before rollout.",
    ],
    "argocd": [
        "Back up Applications, AppProjects, repo credentials and the argocd-cm / argocd-rbac-cm config.",
        "Review CRD changes and apply the target version's manifests in order.",
        "Check ApplicationSet / Notifications controller compatibility.",
    ],
    "fluentbit": [
        "Validate your config against the target version (parser/filter syntax can change between majors).",
        "Roll the DaemonSet gradually and watch for gaps in log delivery.",
    ],
    "github": [  # generic Helm/manifest-deployed tool default
        "Back up the tool's CRDs and configuration before upgrading.",
        "Review CRD/schema changes and apply the target version's manifests.",
    ],
}

_ROLLBACK: dict[str, list[str]] = {
    "rds": [
        "RDS cannot downgrade in place: restore the pre-upgrade snapshot to a NEW instance and "
        "repoint applications (endpoint/DNS).",
        "Minimise writes after the upgrade until validated, so the snapshot stays a viable restore point.",
    ],
    "elasticache": [
        "Engine versions cannot be downgraded in place: restore from a backup to a new cluster on the "
        "previous version and repoint clients.",
    ],
    "eks": [
        "The EKS control plane cannot be downgraded. Keep the previous node group / launch template "
        "available and roll nodes back to the prior AMI if needed.",
        "Re-pin add-ons to their previous compatible versions.",
    ],
    "karpenter": [
        "Re-apply the previous Karpenter version's manifests and CRDs, then let it reconcile nodes back.",
    ],
    "argocd": [
        "Re-apply the previous version's install manifests and restore backed-up CRDs/config if the "
        "schema changed.",
    ],
    "fluentbit": [
        "Re-apply the previous DaemonSet image tag and config; confirm log flow resumes.",
    ],
    "github": [
        "Redeploy the previously running version (pin the prior image tag / Helm chart version) and "
        "restore any backed-up CRDs/config.",
    ],
}

# Extra steps that only apply to a major-version jump.
_PRE_MAJOR: dict[str, list[str]] = {
    "rds": [
        "Major upgrade: run the engine's major-version pre-checks (e.g. pg_upgrade / compatibility "
        "report) and review the AWS major-version upgrade guide.",
    ],
    "eks": [
        "Crossing several minors: plan a sequence of windows — each minor is a separate control-plane "
        "+ node-roll step.",
    ],
}


def _key(spec: ResourceSpec) -> str:
    name = spec.name.lower()
    if name in _PRE:  # tool-specific (karpenter / argocd / fluentbit)
        return name
    return spec.kind


def pre_upgrade_steps(spec: ResourceSpec, *, is_major: bool) -> list[str]:
    key = _key(spec)
    steps = list(_PRE_GENERIC) + list(_PRE.get(key, []))
    if key == "rds" and spec.options.get("multi_az"):
        steps.append("Multi-AZ: the upgrade is applied to the standby then fails over — expect a brief blip.")
    if is_major:
        steps += _PRE_MAJOR.get(key, [])
    return steps


def rollback_steps(spec: ResourceSpec, *, is_major: bool) -> list[str]:
    key = _key(spec)
    return list(_ROLLBACK.get(key, _ROLLBACK["github"])) + list(_ROLLBACK_GENERIC)
