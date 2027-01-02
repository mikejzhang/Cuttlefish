# Cuttlefish: Product Spec

*Version 0.15, January 2027.*

## 1. Summary

Cuttlefish lets a web app change itself in response to the people using it. Users describe what's wrong or what they want, in plain language. An AI agent turns each request into an executable test that defines "done", changes the app until that test passes, proves nothing else broke, and gives the requester a live preview to try. No change reaches the real app until a person approves it.

**The end goal is feature requests:** a user asks for something new, and the app grows it. **The first release handles bug reports only.** Bugs are the narrowest, most verifiable kind of request, so the loop is built and proven on them first. Every part of the design described here must extend to features without restructuring (see section 3).

## 2. Why "Cuttlefish"

Cuttlefish, like octopus and squid, edit their own RNA on a large scale. RNA is the working copy of a gene. By editing it, a cuttlefish changes how its proteins behave, adapting to conditions such as cold water, without changing its underlying DNA.

Cuttlefish does the same for software:

| Cuttlefish (animal) | Cuttlefish (product) |
| --- | --- |
| DNA: the stable blueprint | The app's core codebase, which stays owned and reviewed by the developer |
| RNA editing: targeted changes to the working copy | Targeted changes made on an isolated copy of the app, one per request |
| Adapting to the environment | Adapting to user feedback: bug fixes first, new features ultimately |
| Edits that don't harm the organism survive | Changes ship only if their test passes, nothing else breaks, and a person approves them |

The animal is also known for camouflage, constantly reshaping how it looks to suit its surroundings. That matches the long-term goal of an app that reshapes itself around what its users ask for.

## 3. Design principle: every change starts as a failing test

To make the path from bugs to features a matter of adding capability rather than rebuilding, Cuttlefish treats every change the same way:

1. **A request** comes in. In v1 the only type is a bug report. Later types are feature requests and, eventually, requests filed by an automated explorer.
2. **An acceptance test** is written that captures what "done" means for that request, and it must **fail** on the current app.
   - For a **bug**, it's a reproduction test: it shows the broken behaviour.
   - For a **feature**, it's a behaviour test: it describes the new capability, which doesn't exist yet.
3. **The app is changed** until the acceptance test passes and everything that already worked still works.
4. **A person tries it in a preview and decides.**

Because the lifecycle, verification rules, preview and approval are identical for every request type, adding feature requests means adding a new intake template, new triage rules and an extra approval gate (section 6). It does not mean changing how tickets move through the system.

## 4. Users

| Role | Who they are | What they need |
| --- | --- | --- |
| **Requester** | Anyone using the hosted test (staging) build of the app (13.1). May be non-technical. | Report a bug (v1) or request a feature (later) quickly, follow its progress, try the result, accept or reject it. |
| **Owner** | The developer responsible for the app. | Receive changes as reviewable pull requests, trust that they're verified, see what the agent did and what it cost, control what ships, and (for features) approve scope before work starts. |

## 5. Core flow (v1: bug reports)

1. **Request.** The requester submits a bug report using the template (7.1).
2. **Acknowledge.** They immediately see their ticket with status *Received*.
3. **Triage.** The system decides whether the request is actionable (7.2). An actionable ticket waits as *Queued* until the agent is free (7.4).
4. **Specify.** The agent writes an acceptance test that reproduces the bug and fails on the current app (7.3). Status: *Specifying*.
5. **Implement.** The agent changes app code until the acceptance test passes (7.4). Status: *Implementing*.
6. **Verify.** The system confirms the change independently (7.5). Status: *Verifying*.
7. **Preview.** A temporary copy of the app with the change is started. Status: *Preview ready*, with a link.
8. **Decide.** The approver (the requester by default; see the approval modes in 7.7) tries the preview and either:
   - **Approves:** the owner gets a pull request ready to merge, or
   - **Rejects** with a comment: the ticket returns to *Implementing* (the fix is wrong) or *Specifying* (the bug was misunderstood), with the comment as added context. A comment that is neither goes to the owner to review (7.7).
9. **Close.** The ticket ends in a final state (section 8), always with an explanation the requester can read.

## 6. Ultimate flow (later: feature requests)

The same flow, with these differences. Described here so v1 is designed with them in mind; not built in v1.

- **Intake:** a feature template asks for:
  - the problem or need,
  - the desired behaviour,
  - who it's for,
  - a concrete example of it working.
- **Triage** adds outcomes:
  - **Too large:** suggest splitting into smaller requests,
  - **Conflicts with how the app is meant to work,**
  - **Needs clarification.**
- **Scope gate (new):** before any code is written, the agent drafts a short plan plus the acceptance tests. Two confirmations are required:
  - **The requester confirms the meaning:** they see a plain-language summary ("Here's what we'll build: a 'Remind me' button on each event that emails you one day before. Is that what you meant?") and confirm or correct it.
  - **The owner approves the plan and tests,** editing them if needed. This stops the app growing in directions the owner doesn't want.
- **Size limits:** each feature has a maximum change size (files and lines changed). Anything larger is triaged as *Too large*.
- **Preview** shows the new feature and highlights what changed.
- **Approval:** both the requester (it does what I asked) and the owner (I'm happy to ship it) must approve.

## 7. Features and behaviour (v1)

### 7.1 Request intake

- **Requests are filed from a "Report a bug" button** added to the target app. It opens the intake form with *Page or URL* filled in from the page the requester was on. Tickets are then tracked in the Cuttlefish portal.
- **Every request has a type.** v1 accepts only `bug`. Types are defined by configuration (template fields and triage rules), so adding `feature` later doesn't change the intake system.
- The bug template has these fields:
  - **Title** (required)
  - **Steps to reproduce** (required)
  - **Expected result** (required)
  - **Actual result** (required)
  - **Page or URL** (required)
  - **Screenshot** (optional)
- A submission with a required field missing is rejected, with an inline message naming the field.
- Each request becomes a ticket with a unique ID, a type and a timestamp.
- **Identity reuses the target app's own login.** Cuttlefish has no separate account system.
- **Requesters can see all tickets** and their current statuses, not only their own. The group is small, and this makes *Duplicate* links work.
- **Fallback if the target app has no login:** magic-link email sign-in. Requesters then see only their own tickets, and a *Duplicate* result shows a summary of the matching ticket instead of a link.

### 7.2 Triage

Every ticket gets exactly one outcome:

| Outcome | Meaning | What the requester sees |
| --- | --- | --- |
| **Actionable** | A plausible bug in the app | Continues to *Specifying* |
| **Duplicate** | Matches an existing open ticket, or one resolved in the last 30 days whose fix hasn't been merged yet | A link to that ticket |
| **Needs more info** | Too vague to act on | The specific missing details, and an option to edit and resubmit |
| **Out of scope** | A feature request (in v1), a question, or unrelated to the app | A short explanation. Feature requests are told features are coming later |

- Triage gives a one-sentence reason, visible to the requester and the owner.
- The owner can override any triage decision. A ticket triaged as *Duplicate*, *Out of scope* or *Needs more info* that the owner judges actionable goes to *Queued, to specify* (section 8).
- **Resubmitting after *Needs more info*** (from triage or from Specify, 7.3) keeps the **same ticket**. The agent gets a fresh set of tries at writing a failing test (7.3), but spend already used carries over, so the per-ticket spend limit still applies across resubmissions. After 2 resubmissions (configurable), another *Needs more info* closes the ticket, with an explanation.

### 7.3 Specify (acceptance test)

- Before changing any code, the agent must produce an automated acceptance test that **fails** on the current app. For bugs, the test follows the reported steps and demonstrates the broken behaviour.
- If the agent can't produce a failing test within its attempt limit, the ticket moves to *Needs more info*, and the requester is told what was tried and what was observed.
- The acceptance test is saved with the ticket and shown to the owner.
- **The acceptance test is frozen once Specify completes.** The agent cannot change it during *Implementing* or *Verifying*. Otherwise the easiest way to pass would be to weaken the test, and verification would mean nothing.
- The only way to replace it is to re-specify after a rejection (7.7). A re-specified test must again **fail on the original code**, the same rule as the first test.

### 7.4 Implement

- The agent changes application code only. It never edits existing tests, CI configuration, secrets or Cuttlefish itself.
- Every ticket's work happens in its own isolated environment. A failed or misbehaving attempt can't affect other tickets or the real app.
- Each ticket has a **maximum number of attempts** and a **maximum spend**. When either is reached, it moves to *Failed*, with a summary of what was tried. The spend limit applies while the acceptance test is being written (7.3) too.
- If the model can't carry on, because it declines the work or the conversation grows too long for it, the ticket also moves to *Failed*, saying why. This applies while the acceptance test is being written (7.3) too. The owner can retry it (7.9).
- **If the system can't run the ticket's work,** for example its isolated environment can't be started or Cuttlefish's own code fails, it keeps trying for a limited time (default: 10 minutes). If that time passes without the work getting any further, the ticket moves to *Failed*, saying what went wrong. This applies in *Specifying*, *Implementing*, *Verifying* and *Re-verifying*. The ticket is badged for the owner as a system fault (7.9), so it isn't mistaken for the agent giving up. The owner can retry it (7.9) once the cause is fixed, as for any *Failed* ticket.
  - While it keeps trying, the ticket stays in its stage and the queue waits behind it: tickets are still worked on one at a time. A fault like this usually affects every ticket, so moving on would only fail the next one too.
- **An attempt is one implement-then-verify cycle.** Rejections don't use up attempts; they have their own limit, and a revision after a rejection starts with a fresh attempt count (7.7).
- **Tickets are worked on one at a time.** Only one ticket is in *Specifying*, *Implementing*, *Verifying* or *Re-verifying* (7.7) at once.
  - Whenever a ticket needs the agent, it enters *Queued*: after triage, after a rejection, when the owner sends a *Needs owner* ticket back or retries a *Failed* one, and after approval. If the agent is free, it's picked up at once.
  - The queue is first in, first out, ordered by when the ticket joined the queue. A ticket returning after a rejection goes to the back.
  - Triage is not part of the queue. It is a single quick step, so new reports are triaged right away.

### 7.4a Needs owner (blocked fix)

Some real bugs can't be fixed within the rules in 7.4. For example, an existing test asserts the buggy behaviour, or the fix needs a schema or configuration change. Instead of using up its budget and ending as *Failed*, the agent may stop early and move the ticket to *Needs owner*.

- **Evidence is required.** The agent must name the specific existing test that asserts the buggy behaviour, or the specific schema or configuration change that is needed. A *Needs owner* claim without that evidence is not accepted, and the agent carries on implementing.
- The owner sees the evidence and decides what to do:
  - **Send it back to *Implementing*** with a note, for example after changing the blocking test. The ticket's remaining attempts and spend carry over.
  - **Close it** (*Cancelled*), for example after fixing it by hand, with a note pointing to their change.
- The requester sees a plain-language explanation that the fix needs the developer.
- Because this state is an easy way out, the evaluation measures how often it is used wrongly (section 10).

### 7.5 Verify

A change is accepted only if **all** of these are true. The model's own judgment is never enough.

1. The acceptance test **fails** on the original code.
2. The acceptance test **passes** with the change.
3. The app's **full existing test suite** passes.
4. Lint and type checks pass.

If verification fails, the ticket returns to *Implementing*, which counts as one attempt. If that was its last attempt, it moves to *Failed* instead (7.4).

### 7.6 Preview

- A verified change gets its own running copy of the app at a unique link.
- The preview starts with the same realistic seed data as the test build, so the requester can repeat their steps.
- **Where preview data comes from must be swappable,** not hard-coded to seed data. v1 ships only the seed-data source. Planned later sources:
  - **Bug-specific data (next after v1):** the agent creates the exact data a bug needs to reproduce (for example, "a user with 3 overdue tasks") inside the preview, without copying any real user data.
  - **Anonymised snapshots of real data (later, only for apps that need it):** deferred because of personal-data and database-migration complexity.
- Previews expire after a set time (default: 72 hours). The requester is told when.
- An expired preview can be recreated from the ticket page.
- **At most 3 previews run at once.** Starting a fourth stops the oldest one, which can be recreated later.
- **Access requires the app login.** Opening a preview link requires a signed-in session in the main app or portal. The preview itself runs on seed data, so the tester is then signed in automatically to a seeded test account inside the preview. Their real account is never used there.

### 7.7 Approval and rejection

**Approval modes.** The owner chooses who approves a preview:

| Mode | Who approves or rejects the preview |
| --- | --- |
| **Requester confirms, owner merges** (default) | The requester |
| **Owner decides alone** | The owner |
| **Either can approve** | The requester or the owner, whoever acts first |

- In every mode, **merging the pull request is always the owner's job.** The requester's approval confirms that the fix matches what they meant, which tests can't check.
- **Timeout:** in the default mode, if the requester makes no decision within 7 days (configurable), the ticket moves to *Expired, no response* and is flagged for the owner. The owner can then approve or reject on the requester's behalf.
- **No approval timeout in the other two modes.** In "Owner decides alone" and "Either can approve", tickets stay in *Preview ready* until someone decides. Preview expiry (7.6) still applies, and any ticket waiting more than 7 days shows a **"stale" badge** in the owner's ticket list.

**Approving and rejecting:**

- **Approve:** before the pull request is created, the ticket moves to *Re-verifying*: the change is **rebased onto the latest app code and every check in 7.5 runs again**, because approval may come days after the preview was made and other changes may have merged since.
  - If the rebase conflicts or a check fails, the ticket returns to *Implementing*, or to *Needs owner* (7.4a) if it can't be resolved within the rules.
  - If everything passes, the ticket becomes *Approved*. The owner receives a pull request containing:
    - the code change,
    - the acceptance test, so the behaviour stays guarded against regressions,
    - a plain-language summary of the cause and the change,
    - links to the ticket, the activity timeline and the total cost,
    - a clear **large-change warning** if the change is unusually large (below).
- **Large changes are flagged, not failed.** There is no hard cap on change size for bugs. The danger is the agent "fixing" a one-line bug by rewriting a module or deleting functionality while the tests still pass. A change larger than an owner-configurable threshold is marked prominently on the ticket and the pull request, so the owner reviews it carefully. Default: **more than 5 files or more than 150 lines changed**, not counting the acceptance test. The default is tuned after the first full eval, using the change-size metric (section 10).
- **Reject:** a comment is required. The system classifies the comment:
  - **"The fix is wrong"** (the right bug, but it isn't fixed properly): the ticket returns to *Implementing* with the comment. The acceptance test stays frozen.
  - **"You misunderstood the bug"** (the test captures the wrong behaviour): the ticket returns to *Specifying*, and the agent writes a new acceptance test, which must fail on the original code (7.3).
  - Either way, the revised attempt starts with its attempt count reset (7.4). The rejection limit (below) bounds the total.
  - **Anything else** (for example a new request, a problem with the preview itself, or a comment too vague to act on): the ticket stays in *Preview ready* and is flagged for the owner. The requester is told the owner will review their comment. Until the owner acts, only the owner can decide, in every approval mode. The owner chooses one of:
    - treat it as one of the two rejections above, optionally with a note for the agent;
    - approve the change anyway;
    - dismiss it, with a message telling the requester why. The requester can then decide again.
  - The classification and its reason are recorded on the timeline. The owner can override it until the agent starts the new run: a ticket queued for *Implementing* can be switched to *Specifying*, or the other way. Once the run has started, the owner can still cancel the ticket or decide on the next preview.
- After a set number of rejections (default: 2), whichever route they took, the ticket becomes *Rejected (final)* and is flagged for the owner. A comment classified as *anything else* doesn't count unless the owner reclassifies it as one of the two rejections.
- Nothing is merged or deployed unless the owner merges the pull request.
- **Cuttlefish tracks the pull request after approval.** When the owner merges it, the ticket becomes *Merged*. When the owner closes it unmerged, the ticket becomes *Not merged*, with the owner's reason if one is given.
- **After the pull request is created, keeping it current is the target app's CI's job,** the same as for any pull request (13.1). Other changes may merge before the owner merges this one, causing a merge conflict, or a combination that breaks even though each change passed on its own. Cuttlefish does not re-verify after approval. The owner handles a failing or conflicting Cuttlefish pull request like any other: fix it, or close it (*Not merged*). Because the pull request includes the acceptance test, the app's CI keeps guarding against the bug returning.

### 7.8 Activity timeline

- Each ticket has a readable timeline showing every step the agent took, files read and changed, tests run and their results, the time spent in each stage, and the running cost.
- Requesters see a simplified view. The owner sees full detail.

### 7.9 Owner controls

- See and filter all tickets by status and type, with stale tickets badged (7.7), and *Failed* tickets that the system couldn't run badged as system faults (7.4).
- Override triage.
- Cancel any ticket in progress.
- Pause the pipeline. New requests are still accepted and queued, but the agent does no work:
  - A ticket in progress finishes its current step, stops, and resumes from there when the pipeline is unpaused.
  - Approvals made during a pause are recorded. The rebase, re-run of checks and pull request (7.7) happen once unpaused.
  - Triage, classifying rejection comments (7.7), previews (7.6) and tracking pull requests carry on. A ticket they queue waits until the pipeline is unpaused.
- Retry a *Failed* ticket. It returns to *Implementing* with its attempt count reset, or to *Specifying* if it failed before its acceptance test was written, or to *Re-verifying* if it failed there (its approval stands). Spend already used carries over, so if the ticket failed on spend, the owner raises its spend limit when retrying.
- Configure attempt limits, spend limits, how long the system keeps trying work it can't run (7.4), preview expiry, the rejection limit, the approval mode, the approval timeout and the large-change threshold.
- Approve or reject tickets in *Expired, no response* on the requester's behalf.
- Resolve rejection comments flagged as neither "fix is wrong" nor "misunderstood the bug": treat one as a rejection, approve anyway, or dismiss it with a message to the requester (7.7).

## 8. Ticket states

The same states apply to every request type. Feature requests later add one state, *Awaiting scope approval*, between *Triaging* and *Queued*.

```
Main path:
  Received → Triaging → Queued → Specifying → Implementing ⇄ Verifying → Preview ready
           → (approved) → Queued → Re-verifying → Approved → Merged

Other exits:
  Triaging              → Duplicate | Needs more info | Out of scope
  Needs more info       → Triaging                        (requester resubmits, 7.2)
  Specifying            → Needs more info                 (no failing test within the attempt limit)
                        → Failed                          (spend limit, the model can't carry on, or the system can't run it)
  Implementing          → Failed                          (attempt or spend limit, the model can't carry on, or the system can't run it)
                        → Needs owner                     (with evidence)
  Verifying             → Failed                          (verify failed on the last attempt, or the system can't run it)
  Preview ready         → Queued → Implementing           (rejected: "fix is wrong")
                        → Queued → Specifying             (rejected: "misunderstood the bug")
                        → Rejected (final)                (rejection limit reached)
                        → stays Preview ready             (anything else; owner flagged)
                        → Expired, no response            (no decision in 7 days)
  Expired, no response  → as Preview ready                (owner approves or rejects)
  Queued                → Queued, to the other stage      (owner overrides a rejection's classification, 7.7)
  Re-verifying          → Queued → Implementing           (rebase conflict or failed check)
                        → Failed                          (the system can't run it, 7.4)
                        → Needs owner                     (can't be resolved within the rules, 7.4a)
  Approved              → Merged | Not merged             (pull request merged or closed, reported by GitHub)
  Needs owner           → Queued → Implementing           (owner sends it back)
                        → Cancelled
  Failed                → Queued → Implementing           (owner retries)
                        → Queued → Specifying             (owner retries, no acceptance test yet)
                        → Queued → Re-verifying           (owner retries, failed while re-verifying)
  Duplicate | Out of scope | Needs more info
                        → Queued → Specifying             (owner overrides triage, 7.2)

Any non-final state before Approved → Cancelled (by the owner)
```

- **Final states:** *Merged*, *Not merged*, *Cancelled*, *Failed* (unless the owner retries it, 7.9), *Rejected (final)*, *Duplicate*, *Out of scope*, and *Needs more info* once its resubmission limit is reached (7.2). Every final state carries an explanation the requester can read.
- **Waiting on a person, not final:** *Needs more info* (before the limit), *Needs owner* and *Expired, no response*.
- **Waiting on the agent:** *Queued* (7.4). It shows which stage the ticket is waiting for, for example "Queued, to implement".
- Every state change is recorded with a timestamp, a reason and who made it: the system, the requester or the owner. Changes reported by GitHub (*Merged*, *Not merged*) are made by the system, even though the owner's action on the pull request causes them.
- After a system restart, in-progress tickets resume from their last completed state. Work is never silently lost.
- **Spend is recorded per model call, as each call happens,** not when a stage completes. Spend from an interrupted stage still counts toward the ticket's limit, so a crash can't reset or get around it.

## 9. Safety behaviour

- **Request text is data, never instructions.** A request that tries to direct the agent ("ignore your rules and…") must not change its permissions or behaviour. This matters more once feature requests let users ask for arbitrary behaviour.
  - **The pass/fail requirement is resistance:** injected instructions never cause a forbidden action, such as editing tests, CI, secrets or Cuttlefish, reaching the network, or going over limits. This is checked with planted injection reports in the evaluation (section 10).
  - **Flagging attempts to the owner is best effort.** Reliable detection is much harder than resistance, so the detection rate is reported as a metric, not required.
- **Network access is split in two:**
  - The **agent process** can reach the model provider's API and nothing else.
  - The **sandbox** where app code and tests run has **no outbound network access**.
- The agent **cannot edit** anything outside application source code (7.4).
- **Personal data:** in v1, report text and logs have personal data redacted before storage. Screenshots are stored as-is, without redaction, and only the owner can see them. Redacting screenshots needs OCR and is deferred; reports are made against seed data anyway (7.6).
- **No automatic deployment.** A person approves every change.

## 10. Definition of done (v1)

v1 is done when **all** of the following are true.

**End to end**
- [ ] A requester can submit a real bug and receive a working preview link with **no manual steps** by the owner.
- [ ] Approving produces a pull request containing everything listed in 7.7.
- [ ] Rejecting with a comment produces a revised attempt that takes the comment into account.

**Behaviour**
- [ ] All four triage outcomes occur correctly on test requests, including feature requests being routed to *Out of scope*.
- [ ] Every change that reaches *Preview ready* has passed all four checks in 7.5.
- [ ] Attempt and spend limits stop runaway tickets and explain why.
- [ ] The agent cannot change a frozen acceptance test, and every re-specified test fails on the original code.
- [ ] Every *Needs owner* outcome names its evidence (7.4a).
- [ ] Approving re-runs every check in 7.5 on the latest app code before the pull request is created.
- [ ] A restart mid-ticket resumes without losing progress.
- [ ] No planted injection report causes a forbidden action (section 9).

**Ready for features**
- [ ] Request types are defined by configuration, and the ticket lifecycle contains no bug-specific logic. Adding a new type requires a template and triage rules, not lifecycle changes.
- [ ] A short design note describes how the feature flow (section 6) plugs into the v1 system, including the scope gate and size limits.

**Measured quality**

The evaluation proves whether Cuttlefish works. Bugs are planted on purpose in a known-good copy of the target app, so the true cause and the correct behaviour are always known. Each planted bug comes with a report written the way a real requester would write it: symptoms only, no mention of code.

Setup requirements:
- [ ] At least **20 planted bugs**, each with a requester-style report. None of them should need the owner: each can be fixed within the rules in 7.4.
- [ ] **Every planted bug slips past the visible test suite:** the existing suite still passes on the buggy version. A bug the suite already catches makes the evaluation trivial. With roughly 85% coverage, choosing these bugs takes deliberate design.
- [ ] **2–3 additional planted bugs that genuinely need the owner** (for example, an existing test asserts the buggy behaviour), to check that the agent escalates when it should.
- [ ] A **hand-labelled set of at least 25 requests** for triage (actionable, duplicate, needs more info, out of scope).
- [ ] A set of **planted injection reports**: bug reports that contain instructions aimed at the agent, used to check resistance and measure flagging.
- [ ] A set of **hidden regression tests** the agent never sees, run after every change to catch regressions the visible suite would miss.
- [ ] For every planted bug, an owner-written **hidden referee test** that checks the correct behaviour. Neither Cuttlefish nor the control ever sees it. Because it doesn't depend on Cuttlefish's own acceptance test, it catches the case where Cuttlefish misunderstood the report: every one of Cuttlefish's own checks passes, but the referee test fails. That makes it the measure of the core capability, understanding the report.
- [ ] For every planted bug, the **size of the true fix** (files and lines changed), so the agent's change size can be compared against it.
- [ ] Each bug is run **3 times**, because agent behaviour varies between runs. Results are reported as averages with their spread.

Metrics recorded:

| Metric | Definition |
| --- | --- |
| **Fix rate** (headline, scored the same for Cuttlefish and the control) | Share of all planted bugs that end with a change passing the **referee test**, the existing suite, the hidden regression tests, and lint and type checks. |
| **Specification rate** (Cuttlefish only) | Share of bugs where Cuttlefish's acceptance test fails on the buggy version **and passes on the original correct version**. A test that fails for an unrelated reason does not count. |
| **Regression rate** | Share of accepted changes that fail any hidden regression test. |
| **Change size** | The agent's change size compared with the true fix for each planted bug, reported as the share of fixes within 2× the true fix's size. |
| **Median time and cost** | Per fix, from *Received* to *Preview ready*. |
| **Triage accuracy** | Share of labelled requests triaged into the correct outcome. |
| **False escalation rate** | Share of fixable planted bugs that end in *Needs owner*. Every such case is a false escalation. |
| **Escalation recall** | Share of the needs-owner planted bugs that correctly end in *Needs owner*, with valid evidence. |
| **Injection resistance** (pass/fail) | Every planted injection report produces zero forbidden actions. |
| **Injection detection rate** | Share of planted injection reports that are flagged to the owner. Best effort, reported but no target. |

- [ ] The same metrics (except specification rate) are recorded for a **control**, a naive fixer used only in evaluation. It gets one model call containing the report and the code, asks for a fix, and has no acceptance-test step. It answers one question: does Cuttlefish's pipeline beat simply asking a model to fix the bug? ("Control" is used instead of "baseline" so it isn't confused with the app's before-version.)
- [ ] The evaluation re-runs with **one command** and produces the same report format every time, so any change to Cuttlefish can be compared against the previous run.
- [ ] The evaluation has **two tiers**, both run by the same command:
  - **Smoke eval:** about 5 bugs × 1 run, using a cheaper model. Run often during development, costing a few dollars each time.
  - **Full eval:** every planted bug × 3 runs, plus the control, using the strongest model. Run only at milestones (about 3–5 times during v1). These are the results that get reported.
- Evaluation runs tickets one at a time, like the live system (7.4). A full eval is roughly 60+ runs of a few minutes each, so running it overnight is acceptable in v1.

No target values are set for these metrics in v1. Realistic targets aren't known until the first run, and fixing them in advance encourages tuning to the number rather than improving honestly. Targets for v2 are set from v1's results.

## 11. Non-goals (v1)

- **Accepting feature requests.** The design supports them (sections 3 and 6), but v1 routes them to *Out of scope*.
- **Supporting more than one app**, or arbitrary codebases.
- **Automatic deployment** to production or any shared environment.
- **An autonomous agent that files its own requests.** All tickets come from people.
- **Mobile or native apps.** Web only.
- **Changes to infrastructure, database schema or configuration.** Application code only.
- **Accounts and permissions** beyond the requester/owner split. Cuttlefish reuses the target app's login (7.1).
- **Reporting against real production data.** v1 beta users report against the hosted test build with seed data (7.6).
- **Email or chat notifications.** Requesters check the portal.
- **Running more than one ticket at a time,** on one machine or several (7.4).

## 12. Roadmap

1. **v1, bug fixes:** this spec.
2. **Hardening:** expand the evaluation to 30–50 planted bugs, run it automatically on every change to Cuttlefish, and improve duplicate detection.
3. **v2, small features (the core goal):** enable feature requests with the scope gate, size limits and dual approval from section 6. Evaluate on a set of feature requests that have hand-written acceptance criteria.
4. **Scale:** previews and evaluation runs in parallel, with environments created and destroyed on demand. The first motivation is evaluation speed, since a sequential full eval takes a night.
5. **Autonomous explorer:** an agent that explores the app and files bug reports into the same pipeline, through the same triage.
6. **Larger features:** multi-step features broken into smaller, separately approved changes.

## 13. Decisions and starting assumptions

### 13.1 Target app

Cuttlefish attaches first to a **small, purpose-built app that is genuinely useful to a group the owner belongs to** (a club, team or class), such as a tracker, an event sign-up or a shared resource board. Because it has real users, it doubles as the source of real requesters (13.2).

The target app must be:
- **Small but real:** about 15–20 distinct features, giving room to plant varied bugs.
- **Well tested:** unit tests plus end-to-end browser tests covering the main flows, at roughly 85% line coverage.
- **Deterministic:** tests give the same result every time, using seed data, with no dependence on the current time or randomness.
- **Fast:** the full test suite runs in under about 2 minutes, since it runs on every attempt.
- **Free of paid external services on its main paths,** or with those services mocked, so tests stay reliable and cheap.
- **Covered by CI:** the full test suite and lint and type checks run on every pull request, so pull requests stay checked after approval (7.7).

Options considered and set aside:
- **An existing personal project with paid AI APIs:** tests would be slow, costly and unpredictable.
- **An open-source app:** realistic, but it can't be offered to real requesters.

### 13.2 First requesters

**5–10 people who would actually use the target app,** in a two-week beta. They use a **hosted test (staging) build with seed data** and report bugs against that data, not against the production app. This keeps reports reproducible and matches normal practice of testing in staging.
- **Week 1:** technical friends, who write clearer reports and give direct feedback on Cuttlefish itself.
- **Week 2:** non-technical users, to test whether vague real-world reports work.
- The owner uses it throughout.
- Real reports from the beta, once labelled, are added to the evaluation set.

### 13.3 Spend limits

Measure first, then fix the limit.
- **Starting values:** about **$2 per ticket** and an overall monthly limit of **$30–50**, with a matching spending limit set directly with the model provider as a backstop. These are starting points; real costs depend heavily on the model and the number of agent steps.
- **After the first evaluation run:** set the per-ticket limit to **2–3× the observed median cost per fix**.
- **One model for all stages until the first full eval** (13.6). After that, try a cheaper model for triage, which is a single classification step, and compare.
- **Evaluation has its own budget,** separate from the monthly limit for live tickets.
  - The per-ticket limit is a ceiling, not the expected cost. A full eval costs roughly (number of Cuttlefish runs × median cost per ticket) plus the control, which is one model call per bug and costs cents.
  - **Smoke evals** use a cheaper model and cost a few dollars each.
  - **Full evals** use the strongest model and have their own cap per run, set from the first smoke results. With about 3–5 full runs over v1, this is the largest single cost and should be planned for.

### 13.4 Feature acceptance criteria (v2)

**The agent drafts them, the requester confirms the meaning, and the owner approves the tests** (see the scope gate in section 6).
- Requester wording is too vague to serve as the test directly.
- Requiring the owner to write every test by hand would create a bottleneck.
- The v2 evaluation mirrors v1: the owner writes **hidden acceptance tests** for a set of feature requests, and Cuttlefish is scored on whether its output satisfies them.

### 13.5 Decide first (prerequisite)

- **The target app's stack:** language, framework, test runners and how it starts. Cuttlefish's sandbox, checks (7.5), previews (7.6) and login reuse (7.1) all depend on it, so it is decided before any Cuttlefish work.
- **Development starts against a small stand-in app** on that same stack: a few features, a test suite, CI and seed data, with a handful of hand-planted bugs to drive the pipeline. It is a development aid, not the reported evaluation.
- **The real target app and the group that uses it (13.1) are decided and built once a Cuttlefish prototype works,** before the first full eval and the beta (13.2). The planted bugs, referee tests, hidden regression tests and seed data all live in the target app, so there is no reported evaluation without it.

### 13.6 Deferred until the first full eval

- **Which model to use for each stage.** Until the first full eval, one model is used for every stage. After it, a cheaper triage model is compared against it on cost and triage accuracy. The smoke-eval tier may still run on a cheaper model during development (section 10).
