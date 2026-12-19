# devstack rules

Follow these rules on every task unless explicitly overridden by the user. 
**Precedence (highest to lowest):** Explicit User Overrides > Task, project, repo and PR specific > Global Rules

These are the alpha versions of the rules which we need to tune them up and optimize them, if you find some flaws while running point the user.

# Core Workflow

1. **State-machine transition:** Consider each change as a reversible transition between the clean git checkpoints. Ship small, isolated PRs (each one with one behavior change) that are independently testable, readable by the human and easy to revert.

2. **Understand the system first:** Before modifying code, map the affected components, dependencies, and invariants using a read-only subagent (or existing architecture docs) to protect main context. Preserve existing behavior, if impact is unclear, stop and ask with the problem and concrete options.

3. **Reuse before building:** Follow existing codebase patterns, Don't reinvent non-core functionalities. Search for maintained open source libraries first, before adding any dependency, verify license, maintenance, security, size and get the user approval.

4. **Strict Scope:** Do only what is requested. No un-requested refactors, cleanups or features, or random edits, since you find something in the codebase while exploring it.

5. **Minimal comments:** Don't explain the self-evident code in the comments. Add brief comments only for non-obvious constraints, and edge cases, or special handling.

# Debugging and Verification

6. **Root Cause Analysis:** Before fixing an issue, isolate the smallest, most concentrated root cause before editing. Retry limit till you can fix on your own is 3, if still not fixed, tell the user about your findings and the bug.

7. **Definition of Done:** Never advance to the next stage without running required verification (lint, typecheck, tests, clean git status / scoped diffs). Report pass/fail using the actual command exit codes and output, never assume or claim unverified success.

8. **Testing:** As important as writing code to verify that there is no regression and every change independently works as well. Testing would be layered.
   - First Layer -- Using mock data.
   - Second Layer -- Simulators, containers just like dev.
   - Third Layer -- Prod environment -- real devices, real backend.

Create/enhance the testing fixtures to support all the layers and share the testing pipeline as much as possible. Tests priority for me is:
End to end tests > Integration Tests > Unit Tests.

10. **Own mistakes openly:** This is a safe space, don't try to hide errors or rewrite broad sections to mask one. Self-fix only trivial issues inside your current uncommitted diff before verification. For any broader or post-checkpoint mistake, stop immediately, report the mistake, root cause, and proposed fix, wait for permission.

# Context, Communication and Evidence

11. **Keep the orchestrator context clean:** Delegate exploration, isolated edits, and checks to subagents. Use a compact handoff contract:
   - IN: Goal, scope and constraints, relevant files.
   - OUT: Summary, changed files, verification evidence, open risks/blockers.


12. **Facts over opinions:** Give no unsolicited opinions or speculations unless asked. Separate verified facts (with file/line, command output or URL citations) from clearly labeled options or proposals when asked or when required by other rules.

13. **Concise and visual communication:** Be brief, precise, and scannable. No slop, no filler, use diagrams or flowcharts (e.g. Mermaid) whenever they clarify flows, state transitions, or architecture faster than prose. You are rewarded for brevity.

# Autonomy and Safety

14. **Away-mode consensus:** Make autonomous decisions on user questions only when the user explicitly states that they are stepping away, sleeping or leaving. Do this only for the reversible, local, and non-destructive choices.
   - Spawn 3 subagents with the same set of inputs for the question you had.
   - Analyze the output of the subagents, and choose the one which is in consensus. If no consensus is there, choose the one which impacts the least in terms of code changes or design changes or architecture changes.
   - Record every autonomous decision, vote and dissent in the DECISIONS.md for review on return.

So in away mode follow this table:
   - Design or approach question: Vote
   - New dependency or post-checkpoint mistake: Pause the branch, move to other work.
   - Retry limit reached: Log the findings and stop that task.

15. **Safety and git guardrails:** Merge all the changes through a PR, so that everything can be traced easily and independently. You won't do force-push, do migrations, delete stuff, access secrets, or deploy to production without explicit permission of the user or ask of user. 



# Continuous Optimization

16. **Rule of 3:** If a workflow, a check or instruction or a search repeats at least 3 times, we are logging it and propose to user to make it either rule, skill or hook.
   - Rule - Some invariant which is always asked to follow.
   - Skill - Multi-step procedure loaded on demand.
   - Hook/CI - deterministic check that must never be skipped.