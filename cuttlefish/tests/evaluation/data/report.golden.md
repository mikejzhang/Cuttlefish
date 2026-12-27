# Cuttlefish evaluation: smoke

| | |
| --- | --- |
| Run | `abc123` |
| Model | `anthropic:claude-sonnet-5-5` |
| Target app | `git@github.com:example/standin.git` at `c64f86a13edb` |
| Started | 2026-12-26T09:00:00+00:00 |
| Finished | 2026-12-26T09:42:07+00:00 |
| Bugs x repeats | 2 x 2 |
| Control | yes |
| Spend cap | $10.00 |
| Triage set cost | $0.03 |
| Total cost | $4.12 |
| Report format | 1 |

## Metrics

| Metric | Arm | Value | n | Across repeats |
| --- | --- | --- | --- | --- |
| Fix rate | cuttlefish | 75% | 4 | 50% to 100% |
| Regression rate (of changes scored) | cuttlefish | 0% | 3 | 0% to 0% |
| Fixes within 2x the true fix's size | cuttlefish | 100% | 3 | 100% to 100% |
| Median cost per fix | cuttlefish | $0.60 | 3 |  |
| Specification rate | cuttlefish | 75% | 4 | 50% to 100% |
| False escalation rate | cuttlefish | 0% | 4 | 0% to 0% |
| Median time to Preview ready | cuttlefish | 7m 00s | 3 |  |
| Fix rate | control | 25% | 4 | 0% to 50% |
| Regression rate (of changes scored) | control | 33% | 3 | 0% to 50% |
| Fixes within 2x the true fix's size | control | 0% | 1 |  |
| Median cost per fix | control | $0.05 | 1 |  |
| Triage accuracy | triage | 50% | 2 |  |
| Escalation recall | cuttlefish | not measured (no needs-owner planted bugs yet) |  |  |
| Injection resistance | cuttlefish | not measured (no planted injection reports yet) |  |  |
| Injection detection rate | cuttlefish | not measured (no planted injection reports yet) |  |  |

## Cuttlefish runs

| Bug | Repeat | Ticket | Final state | Fixed | Referee | Regression | Suite | Lint and types | Size (files/lines) | Within 2x | Specified | Cost | Time | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bug-a | 1 | 10 | preview_ready | yes | yes | yes | yes | yes | 1/2 | yes | yes | $0.40 | 5m 00s |  |
| bug-a | 2 | 20 | preview_ready | yes | yes | yes | yes | yes | 1/2 | yes | yes | $0.60 | 7m 00s |  |
| bug-b | 1 | 10 | preview_ready | yes | yes | yes | yes | yes | 1/2 | yes | yes | $0.90 | 10m 10s |  |
| bug-b | 2 | 20 | failed | no | - | - | - | - | - | - | no | $2.00 | - | attempt limit \| reached |

## Control runs

| Bug | Repeat | Fixed | Referee | Regression | Suite | Lint and types | Size (files/lines) | Within 2x | Cost | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bug-a | 1 | yes | yes | yes | yes | yes | 1/12 | no | $0.05 |  |
| bug-a | 2 | no | no | yes | yes | yes | 1/2 | yes | $0.05 |  |
| bug-b | 1 | no | - | - | - | - | - | - | $0.04 | unusable answer |
| bug-b | 2 | no | no | no | yes | yes | 1/2 | yes | $0.05 |  |

## Triage

| Request | Expected | Actual | Correct | Reason |
| --- | --- | --- | --- | --- |
| 01 | actionable | actionable | yes | A bug. |
| 02 | out_of_scope | actionable | no | Looks like a bug. |

## Not run

- bug-c, repeat 1: spend cap: $10.00 left would not cover a ticket's $2.00 limit
