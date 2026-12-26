# Agent Lab architectural review

> Kept for the record. It describes an earlier version, under the earlier name: its links no longer work, and most of
> its findings are fixed.

Reviewed at commit `488442c`.

Agent Lab has addressed most findings from the first review. The highest-value next step is to simplify configuration and onboarding while closing the remaining lifecycle and work-recovery gaps. The existing terminal interface is a practical basis for that work.

## Current state

| Indicator | At the reviewed commit |
|---|---:|
| Python source files | 27 |
| Python application code | 5,412 lines |
| Automated tests | 206 |
| Supported coding agents | 5, plus a shell |
| Runtime Python dependencies | Textual is optional for the terminal UI |
| Working tree during the review | Clean |

Recent commits added authorization checks after calls leave the queue, stale server detection, atomic writes, bounded request concurrency, normalized network rules, overlapping mount validation, per-data-folder Grafana stacks, sandbox reuse checks, and incremental audit event collection. Clone protection during deletion also improved.

## Remaining flaws

### High priority

| Finding | Proposed fix |
|---|---|
| **A stopping session still accepts attachment.** A mocked reproduction confirmed that `attach` dispatches for a manifest marked as stopping. [Attachment](../agentlab/session.py#L461) | Validate the lifecycle state and coordinate the start of attachment with stop operations. |
| **Global network rules can widen access.** Agent Lab reports external Docker Sandboxes allow rules and proceeds. [Start preflight](../agentlab/session.py#L319) · [Global rules](../agentlab/reconcile.py#L72) | Make unexpected access a blocking check for restricted sessions, with a specific, explicit override for users who intend it. |
| **Uncommitted clone changes can be lost on deletion.** A successful Git fetch confirms the transfer of commits. Uncommitted and untracked files can still be present. [Clone recovery](../agentlab/session.py#L713) | Detect dirty worktrees before deleting a sandbox. Keep the workspace and offer to export its changes. |
| **Configuration updates can partially apply.** The settings file, active policy, and server reloads change in separate steps. [Configuration updates](../agentlab/configure.py#L46) · [Server updates](../agentlab/configure.py#L372) | Coordinate validation, revision checks, and writes under one lock. Record which external steps succeeded and make failures recoverable. |
| **Tool discovery can execute a host program before the active folder overlap check.** [Tool discovery](../agentlab/tui_access.py#L346) · [Overlap check](../agentlab/configure.py#L384) | Run the same host program checks before discovery and before saving the server. |

### Medium priority

- Bound the entire upstream exchange. The recent deadline changes improve response handling. Blocking subprocess writes and HTTP connection establishment can still exceed the intended limit. [Gateway transport](../agentlab/gateway.py)
- Support independent tool permissions for two sessions using the same agent on different projects. The current policy is global with overrides by agent type. [Policy evaluation](../agentlab/lab.py#L95)
- Treat a switch from a local model to a hosted model as an access change. Show where prompts and project data may go before applying it. [Sensitive settings](../agentlab/settings.py#L469)
- Make the configuration assistant use the selected local backend, or clearly state its llama.cpp requirement. Agent sessions also support Ollama. [Assistant backend](../agentlab/assistant.py#L55)
- Move SQLite schema setup and migration checks out of the transaction path and into initialization. [Database initialization](../agentlab/lab.py#L45)
- Extend live verification across supported agents, especially actual tool calls, login, and Linux setup. [Manual test plan](MANUAL_TESTS.md)

## Making the code more compact

A **10–20% reduction in application code** is a plausible target. It is an estimate based on overlapping responsibilities. Measure the actual reduction after preserving compatibility and adding the simpler workflows.

| Module | Lines |
|---|---:|
| `session.py` | 810 |
| `lab.py` | 582 |
| `tui.py` | 533 |
| `settings.py` | 476 |
| `configure.py` | 405 |
| `tui_access.py` | 395 |
| Remaining modules | 2,211 |

Six modules account for roughly 59% of application code.

1. **Unify configuration handling.** Have the CLI, terminal UI, presets, and configuration assistant share one path for resolving defaults and overrides, validating the result, previewing access changes, and saving with a revision check. Keep hand-edited JSON supported.
2. **Consolidate runtime state.** Consider moving authoritative session, sandbox inventory, image, and halt records into the existing SQLite database. Keep user-editable settings in JSON. Preserve coordination around external commands and add a migration for existing records.
3. **Use one sandbox per current session.** The ordinary start path creates one sandbox, yet attachment, logging, grants, and cleanup repeatedly work around lists of resources. Normalize legacy records during migration and simplify the common representation.
4. **Build on the existing command runner.** Centralize timeout, JSON response validation, and error formatting for `sbx`, Docker, and Git commands. Keep command-specific semantics visible at the call site.
5. **Share setting metadata.** Reuse declarations for settings with simple validation, defaults, UI labels, and configuration assistant descriptions. Keep explicit checks for permissions and isolation boundaries.

| Refactoring area | Preliminary savings |
|---|---:|
| Configuration workflows | 150–250 lines |
| Runtime state and lifecycle | 200–350 lines |
| UI and CLI duplication | 100–200 lines |
| Settings and command handling | 100–200 lines |
| **Total** | **550–1,000 lines** |

Keep the minimal-dependency approach. The main savings come from removing parallel workflows and representations.

## Making Agent Lab easier for non-experts

### Start with the task

Offer users a small set of task presets before displaying agent configuration, model routing, sharing modes, or network policy.

| Task | Starting configuration |
|---|---|
| **Research** | Search and analyze information with approved tools and no project folder by default. |
| **Review my project** | Give the agent read-only access to the chosen folder. |
| **Work on my project** | Let the agent edit an isolated copy and review its changes afterwards. |
| **Experiment** | Start with an independent workspace and explicit access grants. |

### Offer guided and expert paths in the same TUI

The wizard should be a launch flow inside the existing TUI. On first launch, offer **Guided start** and **Expert workspace**. After that, open the last workspace view and keep both launch actions available from the dashboard. Experts can open the existing **New session** form directly with `n`. The guided flow remains available for anyone setting up an unfamiliar project or model.

| Guided view | Expert workspace |
|---|---|
| Guided start, session status, pending approvals, and contextual actions | Dense session, request, event, and command output panes |
| Task presets and compatible choices | Direct selection of agent, folder, sharing, model, and network |
| Plain-language access and troubleshooting | Exact settings, sandbox identifiers, image status, and diagnostic output |
| **Technical details** on reviews and errors | Existing keyboard shortcuts, access grants, server controls, and project JSON editor |

Both views operate on the same live sessions. Switching views keeps the selected session and allows approvals to be reviewed without restarting anything. Existing CLI options and saved configuration should continue to work. Grafana should be optional for a guided session, with the current monitoring configuration available to experts.

### Wizard screens

| Screen | User decision | Agent Lab behavior |
|---|---|---|
| **What do you want to do?** | Pick a task preset or try a demo. | Explain the workspace in one sentence. Offer a demo with no personal folder. |
| **Which files should the agent see?** | Pick a folder if the task needs one. | Show the resolved path and access. For an isolated Git copy, explain how existing uncommitted changes are handled and how to get the agent's changes back. Offer a read-only review or empty workspace when a private clone is unavailable. |
| **Which AI service should it use?** | Pick a compatible local model or a hosted account. | Detect local models, show the selected agent, and identify where prompts and project data may be sent. Skip model configuration for a plain shell. Show login instructions when needed. |
| **Ready to start?** | Review the plan and resolve setup issues. | Check only the selected sandbox, model, and tools. Show separate results for blocking issues and optional features. Display the effective permissions after applying project settings and presets. |
| **Starting** | Watch progress or retry a failed step. | Report concrete stages such as checking requirements, preparing the workspace, and opening the agent. On success, show **Open agent**, **Review requests**, and **Stop session**. |

The final review should answer four questions at a glance. **Which files can it read? Which files can it change? Where can it send data? Which actions will ask me first?** For example, a project review might show:

> **Review my project · OpenCode**
>
> The agent can read `~/code/my-project`. It can write in its own scratch workspace. The model runs on this computer. The agent will ask before searching OpenAlex. Detailed monitoring is off for this session.

Build this summary from the effective launch settings. If a global network rule or a project override broadens access, show the actual effect and require an explicit decision before proceeding. Explain which tools run on the host and what approving them sends.

### Make setup recoverable

- **Missing sandbox runtime or login.** Show the relevant installation or sign-in step and offer **Check again** on the same screen. Keep the chosen task and folder.
- **Local model unavailable.** Show the models that responded and allow the user to retry detection, pick another compatible service, or return to an offline shell demo.
- **Host configuration needs a restart.** Explain which running sandboxes would be affected and let the user return safely. Confirm a machine-wide change before applying it.
- **Optional monitoring unavailable.** Let the user continue without Grafana and enable it separately when ready.
- **Launch interrupted.** Identify the affected session and offer targeted recovery. If work exists, show what can be recovered before presenting a delete action.

Back and Cancel should be available on each setup screen. Keep choices in memory until the user starts, and make **Remember for this project** an explicit choice. Scope saved defaults to the current project or selected agent, especially when model or access changes affect privacy. A later guided start can reuse those preferences and show a fresh access summary.

### Share implementation with the expert workflow

The existing setup wizard configures models across multiple agents, while the shipped defaults assume a particular llama.cpp model and enable Grafana. Start by reusing model discovery and the existing start path. Extract only the pieces both forms need. [Setup wizard](../agentlab/wizard.py) · [Shipped defaults](../agentlab/default-lab.json) · [Expert launch form](../agentlab/tui.py#L94)

1. **Resolve a launch plan.** Map guided choices to a task preset and session options. Feed the expert form and CLI options through the same resolution and validation. Return the effective settings and permission summary without starting a sandbox or saving configuration.
2. **Make checks actionable.** Return structured results with severity, a short message, and any available recovery action. The wizard can render a retry button, the expert view can show diagnostic detail, and CLI output can render the same result as text. Recheck at launch so a preview does not authorize stale settings.
3. **Reuse the session lifecycle.** After confirmation, submit the plan through the existing start and recovery path. Record which settings actually applied and route either view to the same session and approval controls.
4. **Ship a narrow first version.** Start with a no-folder demo and read-only review against one live-verified agent. Add isolated editing when work recovery is clear. Verify that experts can still open the direct form, use the existing shortcuts, and inspect raw activity throughout.

Test a fresh install with a missing prerequisite, a successful read-only start without Grafana, cancellation with no saved settings, and a retry that preserves choices. Also test switching views with a session and a pending approval active. For a usability trial, observe whether a first-time user can start a session, explain its access, review a request, and stop it without editing JSON or leaving the TUI to find instructions.

### Use plain language in the guided view

| Technical term | Main-screen wording |
|---|---|
| Sandbox | Isolated workspace |
| MCP server | Extra tools |
| Egress rule | Allowed website |
| Read-only mount | Can read my files |
| Read-write mount | Can modify my files |
| Clone | Works on a separate copy |
| Kit hosts | Built-in network access |
| Model provider | AI service |
| Halt | Pause external tools |
| Grafana | Detailed activity dashboard |

### Explain approvals in plain language

> Your research assistant wants to search OpenAlex for papers about sparse signal processing. The search terms will be sent to OpenAlex.
>
> **Allow once** · **Deny** · **Technical details**

Use trusted descriptions and deterministic formatting for known tools. Preserve the full arguments so users can verify what will be sent. Any model-generated summary should be supplemental. [Current approval dialog](../agentlab/tui.py#L49)

### Make project changes easy to recover and review

Show added, modified, and deleted files after an isolated session. Let the user inspect the diff, export changes, and explicitly apply selected changes to the original project. Keep the isolated copy available until its work has been recovered or the user explicitly discards it.

## Extensions and sequence

| Phase | Deliverables |
|---|---|
| **1. Consolidation** | Shared configuration operations, lifecycle fixes, and simpler runtime records. |
| **2. Accessibility** | Guided onboarding, task presets, a simpler TUI, and troubleshooting for the selected task. |
| **3. Supervision** | Plain-language approvals, visual access management, per-session policy, and expiring grants. |
| **4. Project workflows** | Dirty-worktree recovery, diff review, and selective integration. |
| **5. Advanced capabilities** | CPU, memory, and AI usage budgets, benchmarking, and multi-agent collaboration. |

A separate desktop application can follow once the beginner workflow has proven useful in the TUI. That gives the project a simpler experience to carry into a second interface if needed.

## Verification

- All 206 automated tests passed across the initial run and targeted reruns with loopback socket access. The initial run encountered sandbox restrictions on local HTTP test servers.
- Python compilation passed.
- A mocked test reproduced attachment to a stopping session.
- The review did not include a new live Docker Sandboxes integration run.
