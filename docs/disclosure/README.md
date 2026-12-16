# Upstream disclosure (all four reported by the authors on 2026-11-23)

Code references were checked against each project's `main` and latest release on
2026-11-23. Numbers come from `paper/generated/statistics.json` and
`paper/EVIDENCE.md` (§14, §16). Fill in the `[placeholders]` before sending.

| Project | File | Channel | Status upstream |
|---|---|---|---|
| AIBrix | `aibrix-security-report.txt` | **private** email: maintainers@aibrix.ai | Not reported; still salt-blind on `main` |
| Ray Serve | `ray-serve-security-report.txt` | **private** email: security@anyscale.com | Not reported; still salt-blind in 2.60.1 and `master` |
| SMG | `smg-github-issue.md` | public GitHub issue (no `SECURITY.md`) | Not reported; gap still present in `main` source |
| SGLang | `sglang-github-issue.md` (+ `sglang_router_salt_repro.py`, tested) | public GitHub issue (no `SECURITY.md`); optional | Not reported; fixed in the new `sgl-router` 0.1.0, old package still affected |
| vLLM router | none | none | Already salt-scoped |

## Before sending

- **Order.** Send the two private reports first. The public SGLang issue describes
  the same attack, and AIBrix and Ray are still unfixed, so consider filing it only
  after they have replied, or after the disclosure date.
- **Disclosure date.** The drafts propose 90 days, which is about 2027-02-21. STALA
  notification is 2027-02-01, and the archival version appears later. Adjust the
  date to your plan.
- **Double-blind review.** None of the drafts names the paper or ReplicaScope.
  However, public issues filed under your GitHub account carry the same numbers as
  the paper, so a reviewer who searches could link them to you. The private emails
  carry no such risk. If this worries you, file the public issues after reviews are
  in.
- **Attachments.** The reports offer the harness and raw results "on request". For
  the SMG PR, the patch is `router-patch/smg-routing-completeness.patch`, against
  `96f8bd0`; it needs a rebase onto `main`.
