# fitstack store

Skills never assume where data lives. They read and write four things through a
**store**: **docs** (config, goals, milestones, personal rules), the **state log**,
**plans**, and **workouts**. There are two stores; use exactly one per run.

- **App store:** the `fitstack` MCP tools (`mcp__fitstack__*`) are available. Use only
  them: no files, no shell, no data-gatherer, no Strava connector.
- **Folder store:** otherwise. The user's fitstack folder, as [config](config.md)
  describes.

## Operations

| Operation | Folder store | App store |
|---|---|---|
| Read a doc | `AgentReferences/<doc>.md` | `get_doc(name)` |
| Write a doc | write that file | `save_doc(name, markdown)` |
| Read the state log | `state_log`, as [state](state.md) says | `get_state(types, from)` |
| Append a record | append one line to `state_log` | `append_state(record)` |
| Read plans | `plan` records in the state log | `get_plan(from, to)` |
| Save a plan | append the `plan` record | `save_plan` (`plan_date`, `title`, `summary`, `card`, `blocks`, `rationale` = the plan's `reason`) |
| Workouts | `gather` → data-gatherer (logs, Strava, Apple Health) | `get_history(from, to)`, `get_health_metrics` |
| Deliver the card | the reply, and `text-me` if set up | the `card` field of `save_plan` |

Doc names: `config`, `goals`, `milestones`, `personal-rules`.

## App store rules

- **Unattended.** Nobody answers. Never ask the user anything; use the defaults below
  and say what was assumed in the plan's `reason`.
- **No setup.** A missing doc is not an error: config defaults to `distance_units:
  metric`, `weight_unit: kg`, `week_starts: monday`, `text_plans: never`; no goals means
  general fitness; no personal rules means none.
- **Missing tool:** if an operation's tool is not available, skip that step and say so
  in the job's final summary. Never fall back to files.
- Test mode does not apply.
