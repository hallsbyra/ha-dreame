# ha-dreame

`ha-dreame` is a standalone Home Assistant custom integration that adds a Dreame room-cleaning queue beside an existing `dreame_vacuum` setup.

This repository is still an alpha product track, but the migration cutover has happened in the maintainer's HAOS setup. The integration is now the product source for Dreame queue behavior and is intended to become a public HACS custom repository.

## Current Status

- Home Assistant domain: `ha_dreame`
- Upstream dependency: an already configured `dreame_vacuum` vacuum entity
- Default mode: command-disabled and safe for read-only initial installation
- User interface: bring your own; the integration provides a sensor and services
- Cutover status: primary in the maintainer's HAOS setup; private HA wiring lives outside this public repo

## Installation

Use HACS custom repository installation for public alpha testing.

1. In HACS, add this repository as a custom repository with category `Integration`.
2. Install `HA Dreame`.
3. Restart Home Assistant.
4. Add the `HA Dreame` integration from Home Assistant's integrations UI.
5. Select the existing Dreame vacuum entity provided by `dreame_vacuum`.
6. Leave `allow_robot_commands` disabled for initial validation.

Alpha builds may be published as GitHub prerelease versions. If HACS does not
offer the expected alpha tag as the latest version, open the repository in HACS,
enable beta or prerelease visibility, and explicitly select the alpha tag before
restarting Home Assistant.

For local development, see [docs/parallel-install.md](docs/parallel-install.md). Keep machine-specific paths, hostnames, users, tokens, and entity ids out of committed files.

For alpha candidate validation in Home Assistant, follow
[docs/alpha-test-plan.md](docs/alpha-test-plan.md).

For release parity tracking against the previous controller, follow
[docs/parity-checklist.md](docs/parity-checklist.md).

## Configuration

The config flow selects an existing Dreame vacuum. The integration validates that the selected entity exists and is a vacuum before setup completes.

Important options:

- `allow_robot_commands`: disabled by default. When disabled, active robot command services fail before dispatching commands. When enabled, the integration also reconciles the running queue with the robot automatically: it completes rooms, dispatches the next room, retries and resumes as described in [docs/dreame-behavior-knowledge.md](docs/dreame-behavior-knowledge.md). Earlier versions had a separate automatic reconcile option; entries that had commands allowed with it disabled now reconcile automatically.
- Companion observation entities: optional explicit sensor ids for installations where the derived `sensor.<robot>_state`, `sensor.<robot>_task_status`, or `sensor.<robot>_error` names do not match.

Before a controlled command window, call `ha_dreame.get_control_readiness` for
the config entry. It reports the command gate, selected vacuum availability,
queue state, companion entities for running overrides, and the actions that are
currently safe to test without sending any robot command.

### What The User May Do Now

One decision covers the queue actions `start_queue`, `resume_queue`,
`skip_current_room` and `cancel_queue`. The services enforce it, the queue status
sensor publishes it, and `get_control_readiness` returns it:

- `allowed_actions`: the queue services allowed now.
- `blocked_reasons`: a mapping from each other queue service to a reason code.

The sensor recomputes both when the queue or the robot's observed state changes. A
rejected service call carries the reason code as its error translation key.

| Reason code | Meaning |
|---|---|
| `commands_disabled` | `allow_robot_commands` is off. |
| `robot_unavailable` | The vacuum is missing, `unknown` or `unavailable`. |
| `robot_busy` | A previous robot task is still active, or the robot is cleaning, returning or paused. |
| `robot_error` | The robot reports an error. |
| `tank_attention` | A water tank needs attention, so the run cannot continue yet. |
| `queue_empty` | No pending rooms to start. |
| `run_active` | The queue is already running. |
| `not_running` | No run is active, so there is nothing to resume or skip. Cancel stays available: without a run it stops the robot, for example an app-started job. |
| `not_interrupted` | The robot is not waiting for user action, so there is nothing to resume. |

Start with a water tank problem is allowed: it arms a waiting start that begins
automatically once the tanks and robot are ready. Canceling a waiting start needs no
robot command and is always allowed.

## Building A User Interface

The integration is backend only. Versions up to `v0.1.0-alpha.16` also shipped a
dashboard card; it has been removed. When updating from one of those, remove the card
from your dashboards and delete its dashboard resource.

Everything a dashboard, app or script needs is in the queue status sensor and the
`ha_dreame` services:

- `sensor.ha_dreame_queue_status`: the queue state, with `queue_items`,
  `allowed_actions`, `blocked_reasons` and `config_entry_id` among its attributes.
- Edit the queue: `add_queue_room`, `add_queue_zone`, `remove_queue_item`, `move_queue_item`,
  `update_queue_item_overrides` and `clear_pending_queue`.
- Run the queue: `start_queue`, `resume_queue`, `skip_current_room`, `cancel_queue` and
  `update_running_override`.

A zone is a free rectangle on the map, `[x0, y0, x1, y1]` in the robot's own coordinates in
millimeters, the same as the map camera's `rooms` and `calibration_points` use. It runs
between rooms like any other item and takes the same suction, water and repeat overrides. In
`queue_items` its `room_id` is `null` and `zone` holds the coordinates; for a room `zone` is
`null`.

When an item is done and another is waiting, the queue sends it while the robot heads home, so
that it neither docks nor washes the mop in between. The robot's own wash setting still decides:
with "by area" it goes home once the area since the last wash has reached the limit, with "by
room" only zones follow directly, and when only vacuuming it never needs to. It also goes home
when the next item needs another cleaning mode, and when a setting cannot be read.

After a failed run (`out_of_sync` or `blocked`), `clear_pending_queue` resets the queue.
While untouched rooms are still pending, `start_queue` runs them under the normal Start
rules.

## Safety Model

- `ha_dreame` owns its own services, entities, and storage keys under the `ha_dreame` namespace.
- Each config entry stores its queue, including a running or waiting run, in the Home Assistant store `ha_dreame.<entry_id>`, so the queue survives restarts, reloads and options changes. The audit `recent_activity` history is kept in memory only.
- The integration depends on `dreame_vacuum`; it does not replace or authenticate to the robot directly.
- Active robot commands require explicit operator enablement through `allow_robot_commands`.
- Parallel installation of multiple controllers for the same robot is not a target. Avoid parallel active control.

## Current Limitations

- This is an alpha migration project, not a stable release.
- Real-world parity with the previous private queue and dashboard has passed initial cutover use, but remaining release hardening is still tracked in issues.
- Automatic reconciliation runs only while `allow_robot_commands` is enabled; there is no manual reconcile stepping.
- Brand assets for HACS presentation are tracked separately from runtime readiness.
- The public repository intentionally avoids private room names, dashboard files, local hostnames, and local entity ids.

## Removal

Rollback should leave the existing `dreame_vacuum` integration untouched.

1. Disable `allow_robot_commands`.
2. Remove or unload the `HA Dreame` config entry. Removing it also deletes its stored queue.
3. Uninstall the HACS custom repository or remove the local custom component files.
4. Restart Home Assistant when removing custom integration files.

## Validation

Local development is Dockerized. The only required local runtime tool is Docker;
Python 3.13 and the test dependencies are provided by the dev image.

```bash
./scripts/dev check
```

Focused checks:

```bash
./scripts/dev python-check
./scripts/dev test-python
./scripts/dev lint
./scripts/dev shell
```

The dev image uses Python 3.13. GitHub Actions also uses `./scripts/dev`, and
separately runs HACS validation and Hassfest.

## Development Notes

- Use TDD for functional changes and bug fixes.
- Keep commits conventional and preserve red/green chains.
- Update [docs/dreame-behavior-knowledge.md](docs/dreame-behavior-knowledge.md) when runtime debugging reveals durable Dreame behavior.
- Keep public docs and examples generic.
