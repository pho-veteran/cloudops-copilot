# Documentation

| Read | For |
| --- | --- |
| [Capstone report](report/README.md) | What was built, how it was measured, results and limitations |
| [System design](system-design/README.md) | How the system works, in depth |
| [Operations](operations.md) | How to set up, run, check, release, back up and restore |
| [Evidence](evidence/README.md) | Immutable receipts, campaign results, milestone reports and screenshots |

```text
docs/
  report/          README (summary), results (every run and its result), limitations
  system-design/
    README.md               problem, scope, architecture, technology, decisions
    domain-and-data.md      glossary, state machines, workflows, roles, data model
    interfaces.md           processes, REST API, integrations, frontend, connection checks
    intake-and-evidence.md  workload scope and baselines, alert intake, request admission,
                            Kubernetes and Prometheus evidence, job dispatch, run comparison
    knowledge.md            runbook corpus, immutable index, run guidance
    diagnosis-engine.md     context contract, families, egress, engine stages A-E, model,
                            validation, durable lifecycle, findings
    recovery-and-runtime.md jobs, planning, approval and executor safety, verification,
                            restore, resource reports, security
    evaluation.md           rules comparator and rubric, datasets, loop protocol,
                            pre-registered declarations
  operations.md    one guide for operators and contributors
  evidence/        receipts (never edited), engine-loop/ milestone reports, images/
```

Scope, decisions and acceptance live in the
[system tracker #3](https://github.com/pho-veteran/cloudops-copilot/issues/3) and its
EPICs. These pages describe what is implemented. The single-host EC2 lab guide stays
with its OpenTofu root in [deploy/ec2](../deploy/ec2/README.md).

## Conventions

- **Evidence is never edited after capture.** A receipt keeps the paths and digests of its
  time, so older receipts may name pages that were later merged into the files above.
- **Claim levels.** Every result is labelled as fixture-tested, offline (replayed lab
  bundles), local live or EC2 live. One level is never presented as another.
- **Pre-registered text is verbatim.** The declarations in
  [evaluation.md](system-design/evaluation.md#pre-registered-declarations) match their
  registration commits; only link paths change.
- **Language.** Authored pages are in English. Quoted human input keeps its original
  language.
