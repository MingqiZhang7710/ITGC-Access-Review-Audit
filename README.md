# ITGC & Access Review Audit Lab

SOX IT general controls testing for a simulated 200-employee company, done the way an external or internal IT audit team runs a cycle. The lab writes a risk and control matrix first. It then pulls the populations and proves they are complete, samples reproducibly, tests user access, segregation of duties, change management and backups, writes workpapers and a findings memo, and retests after remediation.

The company, **Larkspur Freight Co.**, is fictional. Every person comes from Faker, every email uses the reserved `.example` domain, and no real personal data is involved.

## Results

| | Baseline (Q3) | Retest after remediation |
|---|---|---|
| Key ITGCs effective | **1 / 12 (8.3%)** | **11 / 12 (91.7%)** |
| Exceptions | 88 | 0 open, 1 mitigated |
| Findings | 9 (4 high, 5 medium) | 8 closed, 1 risk-accepted |

![Control pass rate before and after remediation](outputs/demo/pass-rate.png)

[Findings report (PDF)](outputs/demo/ITGC-findings-report.pdf) · [Audit workpapers (Excel)](outputs/demo/ITGC-workpapers.xlsx) · [Risk and control matrix](rcm/rcm.csv) · [SoD rules](rcm/sod_rules.csv) · [Access recertification campaign (Excel)](outputs/demo/recertification/access-recertification.xlsx)

These figures come from the reproducible simulated run in `outputs/demo`. The [live run](#live-run) below repeats the cycle against a real Keycloak server, a real GitHub repository and a real Entra ID tenant.

### What the baseline found

| Control | Test | Exceptions |
|---|---|---|
| AC-01 Leaver access | HR terminations reconciled to Entra ID and Keycloak | 5 Entra and 3 ERP accounts still enabled; 1 sign-in after termination |
| AC-02 Account ownership | Every enabled account matched to HR or the service-account register | 5 orphan accounts, including a test account in the Global Admins group |
| AC-03 Quarterly access review | Campaign completeness, sign-off timeliness, revocations | 5 non-person accounts never reviewed; 1 reviewer incomplete, 2 late; 2 revocations not actioned |
| AC-04 Dormant accounts | Days since last successful sign-in, 90-day limit | 10 dormant accounts (6 Entra, 4 ERP) |
| AC-05 Privileged access | Holders vs approved register; MFA registration | 6 unauthorized privileged accounts; 7 without MFA |
| AC-06 Transfers | Movers' entitlements vs the role matrix | 4 of 9 movers kept 5 entitlements from their old job |
| AC-07 Segregation of duties | 8 rules across ERP roles and GitHub teams | 9 conflicts (7 high risk) |
| CM-01 Independent approval | Sample of 25 of 176 merged PRs + full-population analytics | 6 PRs self-merged or approved before unreviewed commits |
| CM-02 CI before merge | Check runs on the merged head commit | 3 PRs merged with failing CI |
| CM-03 Change ticket | Approved ticket referenced before merge | 8 PRs without an approved ticket |
| CM-04 Restricted path | Branch-protection design + every commit on main | 6 of 6 settings missing; 4 direct pushes to main |
| OP-01 Backups | Sample of 20 of 92 days + full population | None (effective) |

The 25-item change sample found only one of the 17 change exceptions. Full-population analytics found the rest. The workpapers show both columns.

## How the audit is built

```
rcm/                        Risk and control matrix (12 controls, framework mapping), SoD rules, sample-size table
config/lab.toml             Fictional company, periods, thresholds, sampling parameters
src/itgc_lab/
  scenario.py               Faker HR roster + the state of each system, with planted control failures
  exports.py                Writes each population in its API's response shape (Graph, Keycloak Admin, GitHub REST)
  evidence.py               Sealed captures: SHA-256 manifest + IPE record (query, time, count, control total)
  sampling.py               Frequency-based sample sizes, attribute-sampling cross-check, seeded selection
  analytics/                One module per test: access.py, recert.py, sod.py, change.py, ops.py
  remediation.py            Exceptions -> remediation plan -> applied to the systems
  findings.py               Condition / Criteria / Cause / Effect / Recommendation + management action plan
  workpapers.py report.py   Excel workpapers (openpyxl) and the PDF memo (reportlab)
  connectors/               Live Keycloak, GitHub and Microsoft Graph connectors
docker/                     Local Keycloak 26 (the ERP's identity store)
demo-repo/                  Template for the throwaway GitHub change pipeline
tests/                      The analytics must find exactly the planted failures and nothing else
```

**The RCM comes first.** Each control has a risk statement, an objective, a frequency, its nature (preventive or detective, manual or automated) and an owner. It maps to SOX ITGC domains, COSO 2013 principles 10–11, SOC 2 (CC6.1–6.3, CC8.1, A1.2), NIST SP 800-53 Rev. 5 (AC-2, AC-5, AC-6, IA-2(1), CM-3, CM-5, CP-9) and ISO/IEC 27001:2022 Annex A (5.3, 5.15–5.18, 8.2, 8.5, 8.13, 8.32). The mappings are project-authored.

**Complete and accurate populations (IPE).** Every export is written once and hashed into `manifest.json`. The manifest records its source, the query, the extraction time and the record count. Where the system provides a control total, the count is agreed to it: the HRIS headcount report, Graph `$count`, Keycloak `users/count`, GitHub search `total_count` or the backup console summary. Tests refuse to read a capture whose hashes no longer match, and each workpaper cites its inputs by SHA-256.

**Reproducible sampling.** Access controls are tested over the full population. Change and backup controls use attribute samples. The sample size comes from the frequency band in [`rcm/sample_size_guidance.csv`](rcm/sample_size_guidance.csv), a project-authored table in line with common practice. It is cross-checked with the zero-deviation formula *n* = ln(1−0.90)/ln(1−0.10) = 22. Each sample is drawn with `random.Random` seeded from `sha256("<seed>:<test>")`, so a rerun selects the same items.

**Test of design vs test of operating effectiveness.** CM-04 inspects the branch-protection configuration, which is a test of design. AC-03 tests whether the review population is complete (design) and whether the review operated. Every other test is a test of operating effectiveness over the period.

**Deficiency evaluation.** Findings are rated high, medium or low. High findings are flagged for evaluation as potential significant deficiencies. That evaluation needs compensating business-process controls and financial statement context, which a lab does not have, so no material weakness is concluded.

**Remediation and retest.** `remediation.py` turns each exception into an action, such as disabling an account, removing an entitlement, enforcing MFA, registering a service account, accepting an SoD risk with a compensating control, or enabling branch protection. The retest covers activity after remediation: new leavers handled on time, every change merged under branch protection, the next quarterly review run with the fixed tool, and daily backups.

**Access recertification.** `analytics/recert.py` routes every account, including service accounts, to a reviewer. It produces a review packet per manager and records sign-offs in a hash-chained audit trail.

## Reproduce the simulated run

Python 3.11 or later.

```powershell
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m itgc_lab simulate --out outputs/demo --force
python -m itgc_lab verify outputs/demo/evidence/baseline
python -m unittest discover -s tests -v
```

The unit tests check that each analytic flags exactly the failures the scenario planted, with no false positives. They also check that a tampered export is rejected, that two runs produce byte-identical manifests, and that the retest reaches 11 of 12.

## Live run

On December 16, 2026 the full cycle ran against live systems: Keycloak 26.8.2 (76 ERP accounts), a Microsoft Entra ID test tenant (220 lab users, 3 privileged groups) and the public repository [`itgc-lab-change-demo`](https://github.com/MingqiZhang7710/itgc-lab-change-demo), which used GitHub Actions CI and a second account as the independent reviewer. The demo repository is kept as evidence. Its pull requests, reviews, check runs and branch protection can be inspected, and it holds no credentials.

| | Live baseline | Live retest |
|---|---|---|
| Key ITGCs effective | **1 / 12 (8.3%)** | **11 / 12 (91.7%)** |
| Access exceptions (AC-01 to AC-07) | 61, the same as the simulated run | 0 open, 1 SoD conflict accepted with a compensating control |
| Change population | 18 merged PRs and 57 commits on main, all tested | 8 merged PRs and 24 commits under branch protection |
| Change exceptions | 3 without valid independent approval, 2 merged with failing CI, 3 without an approved ticket, 2 direct pushes, 6 of 6 branch-protection settings missing | 0 |

![Live run pass rate](outputs/live/pass-rate.png)

- **IPE.** Each live population was agreed to its system control total: Entra users 220 = Graph `$count`, Keycloak users 76 = `users/count`, merged PRs 18 = GitHub search `total_count`.
- **Remediation.** 54 actions were logged. They were 24 Graph calls (disable accounts, remove group members, register MFA methods), 20 Keycloak Admin API calls (disable accounts, remove roles, enforce OTP), the GitHub `ticket-link` required check and branch protection, 3 on-time leaver disables in the retest window, and 5 actions on simulated systems.
- **Free-tier fallback.** The tenant has no Entra ID P1/P2 licence, so Graph returned 403 for `signInActivity` and the registration-details report. MFA was read per privileged member from the authentication-methods API, sign-in dates came from the simulated log, and the manifest records both.
- **Cleanup.** After the run, the Entra lab users and groups were deleted and purged, and the Keycloak realm was deleted. Aggregate results are in [`outputs/live/results.json`](outputs/live/results.json). The raw live captures stay local because they contain tenant identifiers.

The live run uses three real systems: Keycloak 26 in Docker, a public GitHub repository with Actions CI, and a Microsoft Entra ID test tenant. HR, backups, GitHub organization teams and the previous quarter's review records stay simulated, and every manifest entry states its source.

```powershell
docker compose -f docker/docker-compose.yml up -d
python -m itgc_lab entra-login                       # device code; you sign in yourself
python -m itgc_lab live-setup --repo <you>/itgc-lab-change-demo --reviewer <second-account>
python -m itgc_lab live-seed --entra                 # needs GH_REVIEWER_TOKEN in .env (see .env.example)
python -m itgc_lab live-baseline
python -m itgc_lab live-remediate
python -m itgc_lab live-retest
python -m itgc_lab live-teardown --delete-repo
docker compose -f docker/docker-compose.yml down
```

- **GitHub.** The owner account authors every change. A second account gives the independent approvals, because GitHub does not let authors approve their own pull requests. Branch protection on a free account needs a public repository.
- **Entra ID.** Lab users are tagged `companyName = "Larkspur Freight Co. (lab)"`, and extraction and teardown touch nothing else. Every account gets a random password that is never stored and must be changed at first sign-in. Teardown deletes and purges every lab object. Without an Entra ID P1/P2 licence, Graph returns no `signInActivity` and no registration report. The connector then reads MFA per privileged member from the authentication-methods API and merges sign-in dates from the simulated log, and the manifest says so.
- **Keycloak.** Keycloak keeps no last-login field, so the lab application stores `last_login_at` as a user attribute. OTP credentials are imported for privileged users that have MFA, and remediation enforces `CONFIGURE_TOTP`.
- **Privacy.** Live captures contain real tenant object IDs, so `runs/` is Git-ignored. Only the aggregate results are published.

## Limitations

- Root causes and management responses are simulated interviews.
- A real retest of operating effectiveness needs a longer period of operation after remediation than this lab provides.
- The deprovisioning test checks account state at the as-of date and sign-ins after termination. It does not measure the time to disable from audit logs.
- Sample sizes follow a practice table, not a firm's proprietary methodology.

## License

MIT
