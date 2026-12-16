"""Audit findings in Condition / Criteria / Cause / Effect / Recommendation form.

The numbers come from the test results. The cause and the management responses are the
lab's simulated management interviews and are labelled as such in the report.
"""
from __future__ import annotations

from datetime import timedelta

from .analytics.common import TestResult

RATING_ORDER = {"High": 0, "Medium": 1, "Low": 2}


def _classification(rating: str) -> str:
    return {"High": "Deficiency - assess as a potential significant deficiency (aggregate with compensating "
                    "business-process controls before concluding)",
            "Medium": "Control deficiency",
            "Low": "Control deficiency (low)"}[rating]


def build_findings(base: list[TestResult], retest: list[TestResult], remediation_date) -> list[dict]:
    b = {r.control_id: r for r in base}
    rt = {r.control_id: r for r in retest}
    due = lambda days: (remediation_date + timedelta(days=days)).isoformat()  # noqa: E731
    out = []

    def add(fid, controls, title, rating, condition, criteria, cause, effect, recommendation, owner, action, days):
        if all(b[c].passed for c in controls):
            return
        statuses = [rt[c].conclusion for c in controls if c in rt]
        if all(rt[c].passed for c in controls if c in rt):
            status = "Closed - retest passed"
        elif all(rt[c].passed or rt[c].mitigated and not rt[c].exceptions for c in controls if c in rt):
            status = "Open - risk accepted with compensating control"
        else:
            status = "Open - retest failed"
        out.append({"id": fid, "controls": ", ".join(controls), "title": title, "rating": rating,
                    "classification": _classification(rating), "condition": condition, "criteria": criteria,
                    "cause": cause, "effect": effect, "recommendation": recommendation,
                    "mgmt_owner": owner, "mgmt_action": action, "mgmt_due": due(days),
                    "exceptions": sum(len(b[c].exceptions) for c in controls),
                    "retest_status": status, "retest_conclusions": "; ".join(statuses)})

    m = b["ITGC-AC-01"].metrics
    add("F-01", ["ITGC-AC-01"], "Terminated workers retained active access", "High",
        f"Of {m['terminations_in_scope']} workers terminated in the last 12 months, {m['persons_with_exception']} still had "
        f"enabled accounts: {m['entra_terminated_enabled']} in Entra ID and {m['keycloak_terminated_enabled']} in the ERP. "
        f"{m['post_termination_signins']} account signed in successfully after its owner's termination date. One "
        "of the enabled leaver accounts belonged to a systems administrator and was still in a privileged group.",
        "ITGC-AC-01 requires leaver accounts to be disabled by the next business day (NIST SP 800-53 AC-2 and PS-4; "
        "SOC 2 CC6.2; ISO 27001 A.5.18).",
        "Simulated management response: HR sends termination notices by email. There is no ticket or reconciliation, "
        "and ERP accounts are local to Keycloak, so disabling the Entra account does not cover them.",
        "Former workers or anyone holding their credentials could reach financial data or act in the ERP. Activity "
        "after termination cannot be attributed to an authorized user.",
        "Trigger leaver tickets automatically from the HRIS for every in-scope system. Reconcile HR terminations to "
        "all identity stores weekly. Investigate the post-termination sign-in.",
        "IT Operations Manager", "Automated HRIS-driven leaver workflow plus a weekly reconciliation; incident opened "
                                 "for the post-termination sign-in.", 30)

    m = b["ITGC-AC-02"].metrics
    add("F-02", ["ITGC-AC-02"], "Accounts without an owner", "Medium",
        f"{m['orphans']} enabled accounts ({m['entra_orphans']} Entra ID, {m['keycloak_orphans']} ERP) match neither an "
        "HR worker nor the service-account register. They include a test account in GRP-PRIV-GlobalAdmins and an ERP "
        "test account with invoice-entry and payment-approval roles.",
        "ITGC-AC-02 requires every account to belong to a worker or a registered, owned service account (AC-2; CC6.1).",
        "Simulated management response: test and consultant accounts were created ad hoc, and the monthly "
        "reconciliation was not performed during the quarter.",
        "Nobody is accountable for activity on unowned accounts, which are attractive targets because their misuse goes "
        "unnoticed.",
        "Disable unowned accounts. Register genuine service accounts with an owner and a purpose. Perform and evidence "
        "the monthly reconciliation.",
        "IT Operations Manager", "Accounts disabled or registered; monthly reconciliation added to the ITOps checklist.",
        14)

    m = b["ITGC-AC-03"].metrics
    add("F-03", ["ITGC-AC-03"], "Quarterly access review incomplete and not followed through", "Medium",
        f"In the quarterly campaign, {m['incomplete_reviewers']} of {m['reviewers']} reviewers did not complete their "
        f"review and {m['late_signoffs']} signed off late. {m['revocations_not_actioned']} revoke decisions were never "
        f"carried out. {m['population_gap_accounts']} accounts with entitlements, all without an employee ID, were never "
        "presented for review.",
        "ITGC-AC-03 requires a complete review population, sign-off within 14 days and removal of revoked access "
        "within 7 days (AC-2(j), AC-6(7); CC6.2/CC6.3).",
        "Simulated management response: the campaign extract joined accounts to HR on employee ID and silently "
        "dropped the rest. Revocations went into a shared mailbox that nobody tracked.",
        "Inappropriate access that the review should catch survives, and the review cannot be relied on as a "
        "compensating control for the provisioning findings.",
        "Route non-person accounts to their registered owners. Escalate overdue reviewers. Track every revoke decision "
        "to closure with evidence.",
        "Chief Information Officer", "Recertification tool updated (owner routing, sign-off log, revocation tracking); "
                                     "next campaign run in Q4.", 45)

    m = b["ITGC-AC-04"].metrics
    add("F-04", ["ITGC-AC-04"], "Dormant accounts not disabled", "Medium",
        f"{m['dormant']} enabled accounts of active workers ({m['entra_dormant']} Entra ID, {m['keycloak_dormant']} ERP) "
        "had no successful sign-in for more than 90 days. Two belong to workers on extended leave, and one has never been used.",
        "ITGC-AC-04 requires interactive accounts inactive for more than 90 days to be disabled (AC-2(3); CC6.2).",
        "Simulated management response: the automated disable job ran in report-only mode and its exception report "
        "was not reviewed.",
        "Unused accounts can be taken over without the owner noticing.",
        "Switch the job to enforce mode. Disable accounts during leave of absence. Review the exception report monthly.",
        "IT Operations Manager", "Job set to enforce; leave-of-absence step added to the HR process.", 21)

    m = b["ITGC-AC-05"].metrics
    add("F-05", ["ITGC-AC-05"], "Unauthorized privileged access and missing MFA", "High",
        f"Of {m['privileged_accounts']} privileged accounts, {m['unauthorized_privileged']} are not on the approved "
        f"register (a DevOps engineer, a transferred identity administrator, a terminated administrator, a test "
        f"account and a finance user with ERP user-admin rights). {m['privileged_without_mfa']} privileged human "
        "accounts have no MFA method.",
        "ITGC-AC-05 restricts administrative access to approved IT personnel with MFA (AC-6(5), IA-2(1); CC6.1/CC6.3; "
        "ISO 27001 A.8.2, A.8.5).",
        "Simulated management response: group membership changes do not require approval against the register, and "
        "MFA is not enforced by policy for administrators.",
        "Unauthorized or easily compromised administrators can change security settings, grant access or alter data, "
        "which undermines every other access control.",
        "Remove the unauthorized privileged access. Enforce MFA for all administrators through policy (Entra "
        "Conditional Access or Security Defaults, and Keycloak OTP). Approve privileged group changes against the register.",
        "Chief Information Officer", "Unauthorized access removed; MFA enforced; privileged groups made role-assignable "
                                     "with approval.", 14)

    m = b["ITGC-AC-06"].metrics
    add("F-06", ["ITGC-AC-06"], "Access not adjusted after transfers", "Medium",
        f"{m['movers_with_residual']} of {m['transfers_in_scope']} workers who transferred in the last 12 months kept "
        f"{m['residual_entitlements']} entitlements from their former role. One combination creates an SoD conflict "
        "(purchase-order creation with goods receipt), and another keeps ERP user-admin and Entra user-admin rights in Sales.",
        "ITGC-AC-06 requires former-role access to be removed within 5 business days of a transfer (AC-2, PS-5; "
        "CC6.3; ISO 27001 A.6.5).",
        "Simulated management response: transfers only trigger requests for new access. There is no step that removes "
        "the old access.",
        "Access accumulates over time, which creates SoD conflicts and excessive privilege.",
        "Add a removal step for the former manager to the transfer workflow, and compare movers with the role matrix "
        "each month.",
        "IT Operations Manager", "Transfer workflow updated; residual access removed.", 30)

    m = b["ITGC-AC-07"].metrics
    add("F-07", ["ITGC-AC-07"], "Segregation-of-duties conflicts", "High",
        f"{m['sod_conflicts']} conflicts across {m['rules']} rules ({m['high_risk_conflicts']} high risk). They include "
        "vendor maintenance with payment approval, invoice entry with payment approval, journal posting with approval, "
        "payroll maintenance with approval, and a developer who administers the repository and pushed directly to main.",
        "ITGC-AC-07 prohibits conflicting role combinations unless a CFO-approved compensating control exists (AC-5; "
        "CC6.3; ISO 27001 A.5.3; COSO Principle 10).",
        "Simulated management response: role requests are not checked against the SoD rule set before provisioning.",
        "A single person could create and pay a fictitious vendor, or change and release code without independent "
        "review, and the fraud or error would go undetected.",
        "Remove the conflicting roles. Add an SoD check to role requests. Document compensating controls where a "
        "conflict cannot be avoided.",
        "Chief Financial Officer", "Conflicts removed except payroll (three-person team), which is accepted with a "
                                   "compensating review by the HR Director each cycle.", 30)

    mc1, mc4 = b["ITGC-CM-01"].metrics, b["ITGC-CM-04"].metrics
    add("F-08", ["ITGC-CM-01", "ITGC-CM-04"], "Changes reached production without independent review", "High",
        f"The main branch had no branch protection, so all {mc4['design_gaps']} required settings were missing. "
        f"{mc1['prs_with_exception']} of {mc1['population']} merged pull requests lacked a valid independent approval "
        f"(self-merged without review, or approved before later unreviewed commits), and "
        f"{mc4['direct_pushes']} commits were pushed straight to main. The attribute sample of {mc1['sample_size']} found "
        f"{mc1['sample_exceptions']} of them; full-population analytics found the rest.",
        "ITGC-CM-01/CM-04 require one non-author approval on the final commit and technical prevention of direct "
        "changes (CM-3, CM-5; CC8.1; ISO 27001 A.8.32).",
        "Simulated management response: review was treated as a team norm, not an enforced rule, and a developer kept "
        "repository admin rights from a past migration.",
        "Unauthorized or erroneous code could reach production undetected, which affects the integrity of the "
        "integration that posts invoices and payments to the ERP.",
        "Enable branch protection on main (PR required, one approval, dismiss stale approvals, last-push approval, "
        "required checks, enforce for admins, block force pushes). Remove developers from repo-admins.",
        "Director of Engineering", "Branch protection enabled; repo-admins limited to IT Operations.", 7)

    mc2, mc3 = b["ITGC-CM-02"].metrics, b["ITGC-CM-03"].metrics
    add("F-09", ["ITGC-CM-02", "ITGC-CM-03"], "Changes merged with failing tests or without an approved ticket", "Medium",
        f"{mc2['prs_with_exception']} pull requests were merged while CI was failing, and {mc3['prs_with_exception']} had "
        "no approved change ticket (missing reference, or ticket still Open at merge).",
        "ITGC-CM-02/CM-03 require passing CI and an approved change ticket before merge (CM-3, CM-3(2), CM-4; CC8.1).",
        "Simulated management response: CI and the ticket link were advisory, and hotfixes skipped the change board.",
        "Untested or unauthorized changes increase the risk of processing errors and weaken the audit trail.",
        "Make CI and a ticket-link check required status checks. Define an emergency-change procedure with "
        "retrospective approval.",
        "Director of Engineering", "Required checks 'test' and 'ticket-link' added; emergency-change SOP issued.",
        14)

    m = b["ITGC-OP-01"].metrics
    if not b["ITGC-OP-01"].passed:
        add("F-10", ["ITGC-OP-01"], "Backup failures not resolved on time", "Medium",
            f"{len(b['ITGC-OP-01'].exceptions)} exceptions across {m['days']} days.", "ITGC-OP-01 (CP-9; A1.2).",
            "To be confirmed with management.", "Data may not be recoverable.", "Resolve failures within 24 hours.",
            "IT Operations Manager", "To be agreed.", 30)
    out.sort(key=lambda f: (RATING_ORDER[f["rating"]], f["id"]))
    return out
