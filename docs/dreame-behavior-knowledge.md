# Dreame Behavior Knowledge

## Purpose

This document captures observed Dreame robot behavior that should shape queue orchestration,
state reconciliation, and regression tests in `ha_dreame`.

It is public-safe by design. Use generic entity examples and avoid private room names, hostnames,
paths, tokens, and installation-specific assumptions.

## Documentation Rule

Update this document whenever runtime debugging reveals durable behavior that should influence the
integration. Each new entry should include:

- confidence: `Observed`, `Inferred`, or `Unknown`
- the relevant generic signals
- the controller implication
- follow-up tests or implementation tasks

Confirmed regressions should become automated tests in the same or next focused slice.

## Confidence Legend

- `Observed`: verified from runtime logs, state history, or repeatable manual testing.
- `Inferred`: likely from observed behavior or code, but not fully proven.
- `Unknown`: needs a planned experiment before it can drive controller behavior.

## Canonical Signals

Use these signals first when debugging or designing reconciliation logic. Entity ids below are
examples only.

| Signal | Meaning | Notes |
|---|---|---|
| `vacuum.<robot>` state | High-level robot state such as `cleaning`, `returning`, `paused`, or `error` | Useful but too coarse for dock and wash nuance |
| `sensor.<robot>_state` | Detailed robot phase such as washing, sweeping, drying, or paused wash states | Better for dock-prep and wash state machines |
| `sensor.<robot>_task_status` | Task lifecycle such as room cleaning or completed | Can be stale briefly after dispatch |
| `sensor.<robot>_current_room` | Robot-reported current room | Context signal, not strict proof of intended target room |
| `sensor.<robot>_error` | Robot error or maintenance code | Some error states are recoverable operator states |
| `sensor.<robot>_self_wash_base_status` | Dock wash state such as idle, washing, or paused | Important for low-water and dock-prep recovery |
| `sensor.<robot>_clean_water_tank_status` | Clean-water tank presence | Useful to detect refill completion |
| `sensor.<robot>_cleaning_progress` | Job progress percentage | Secondary signal; not sufficient by itself |
| `sensor.<robot>_cleaned_area` | Cleaned area in the current job | May help explain wash decisions |
| `number.<robot>_self_clean_area` | Configured area between wash cycles | May affect when the robot returns to wash |

## Observed Behavior Rules

### Explicit Start While A Water Tank Needs Attention (2026-09-09)

- Confidence: `Observed`: a room added with `clean_water_tank_status=low_water`
  stayed idle after the tank was refilled. Audit history contained an add-room
  request but no start request until a later manual Start. The disabled button
  had prevented the user from registering their intent.
- Controller behavior: with robot commands allowed (which also runs automatic
  reconciliation), Start accepts a tank-blocked queue as `waiting_for_tanks`, leaving its rooms pending.
  A user interface should confirm that it will start automatically when the tanks and robot are
  ready, and offer Cancel. Adding rooms alone never arms automatic start.
- The existing 20-second reconcile interval releases the request once both tank
  sensors are ready and the robot has no other active task, pause, error or loss
  of availability. Cancel, clearing the queue, or removing its last room disarms
  the request. Waiting cancellation sends no robot commands.
- A failed deferred dispatch ends in `out_of_sync` rather than retrying indefinitely.
  Like the rest of the queue, an armed request is stored and survives an integration
  reload or HA restart (see The Queue Survives Home Assistant Restarts). Existing
  busy-task and paused-drying protections remain; this exception is specifically for an
  explicit Start with tank problems.
- Audit entries include queue state and target item/room, linking the accepted
  waiting request to subsequent `automatic_reconcile` robot dispatch.
- Tests cover clean/dirty tank recovery, duplicate Start and interval ticks,
  cancellation/removal, absent intent, entries migrated from the removed automatic
  reconcile option, other
  robot states and failed dispatch.

### One Control State Decides What The User May Do

- Confidence: `Inferred`: a design rule that applies the observed Start and tank-wait
  entries below to every place that offers queue actions.
- Behavior: the service guards, the control readiness service and the card each
  derived whether Start, Continue, Skip and Cancel were possible, and disagreed. The
  readiness service offered Start while the previous robot task was still active,
  Start checked vacuum availability only for a tank-blocked queue, Start accepted an
  absent task status while the tank-wait release demanded `completed`, and the card
  recognized one backend rejection by matching its English message.
- Controller implication: a pure `control_state(queue, observation, commands_enabled)`
  allows each queue action or blocks it with a stable reason code. Services reject
  with that code, the queue status sensor publishes `allowed_actions` and
  `blocked_reasons` (recomputed on robot state changes, written only when they change),
  and user interfaces render them. Start and the tank-wait release share one readiness rule:
  the vacuum is available, no previous task is active (an absent task status counts as
  none), and the robot is not cleaning, returning, paused or in error. A tank problem
  turns Start into a waiting start instead of a rejection. Start therefore no longer
  dispatches to a paused robot or one that reports an error with a settled task, which
  it used to. Cancel applies only to a running or waiting queue, and canceling a waiting
  start needs no command gate because it sends no robot command.
- Test implication: pure control-state coverage per reason, service rejections carrying
  the reason, readiness and sensor attributes, and sensor recomputation on robot changes.

### Paused Tasks Hidden By Docked/Drying State (2026-09-05)

- Confidence: `Observed`.
- A robot can report `vacuum=docked`, dock phase `drying`, task `room_cleaning`,
  and `sensor.<robot>_status=paused` simultaneously. The vacuum `paused` attribute
  can be false even while the status sensor and vacuum `status` attribute say paused.
- `sensor.<robot>_error` can clear to `no_error` while the dirty-water tank still
  reports `not_installed_or_full`. The persistent tank sensor must block robot dispatch,
  manual resume and automatic recovery. Present but unavailable tank sensors also
  block; an absent optional sensor remains compatible with existing installations.
- A pause with no tank problem in the current room still requires explicit continuation;
  paused drying is not treated as paused washing. Show `Paused` and the tank
  problem instead of claiming that a room is being cleaned.
- Regression coverage exercises the combined signals, tank recovery and command gates.

### A Room Stopped By The Tanks Continues Once They Are Back (2026-11-26)

- Confidence: `Observed`.
- Behavior: during pre-wash a full dirty-water tank raised `dirty_water_tank` and the tank
  sensor reported `not_installed_or_full`. The robot paused (`washing_paused`), the error
  cleared within a minute, and the dock moved on to `drying` with task `room_cleaning`.
  After the tank was emptied and reinstalled the robot stayed in the dock, first with
  status `paused` and later `sleeping`, and never continued the room on its own. The
  vendor app offers Continue in that state.
- Controller implication: the dispatch tracking remembers `tank_interruption_seen` when a
  tank sensor blocks or a tank error code is reported while the room awaits completion.
  Once no tank blocks and no other error is present, a room that stopped in the dock
  (paused, task `*_paused`, paused dock prep, drying, or docked/idle without dock work)
  is resumed with `vacuum.start` after the normal retry interval, once. Confirmed active
  cleaning, a manual resume or a resume decision clears the flag. A robot that is already
  washing, cleaning or returning is left alone. This replaces the 2026-09-05 rule that
  paused drying always waits for the user, which left a refilled queue stuck.
- Test implication: cover the flag from tank sensor and tank error code, resume from
  paused drying, sleeping in the dock and `*_paused`, the retry interval, a remaining error
  or tank block, a working robot, and older stored tracking without the flag.

### The Mop Pad Reminder After A Task Is Not An Error (2026-11-26)

- Confidence: `Inferred`: `dreame_vacuum` classifies `clean_mop_pad` (fault 114) as a
  dismissible warning; a start with it present was not attempted before this rule.
- Behavior: after a finished task the robot can report `sensor.<robot>_error=clean_mop_pad`
  ("the cleaning task is complete, please clean the mop pad washboard"). It stays until
  the warning is cleared, also after the washboard is cleaned.
- Controller implication: treat `clean_mop_pad` like no error. Start, resume and the
  reconcile error holds ignore it. Other `dreame_vacuum` warnings such as an empty water
  tank or a removed mop still block, because they stop cleaning.
- Test implication: cover start readiness and the error classification with the reminder.

### The Queue Survives Home Assistant Restarts

- Confidence: `Inferred`: the storage rule is a design decision; how the robot behaves
  across an HA restart is not observed separately.
- Behavior: the queue used to live only in memory. An HA restart, integration reload or
  options change emptied it, so a running queue lost its remaining rooms while the robot
  kept cleaning the current one, and an armed waiting start disappeared.
- Controller implication: each config entry keeps its queue, including the current room's
  dispatch tracking, in the HA store `ha_dreame.<entry_id>` (version 1). Every queue
  commit schedules a save one second later; unload writes the latest state at once and
  HA's final write flushes a pending save on shutdown. Setup restores exactly what was
  saved, including `running` and `waiting_for_tanks`, before the interval tick and the
  listeners start, and reconciliation continues from the observed robot state. A room the
  robot finished during the downtime completes when the saved tracking had seen the task
  status clear; tracking saved right after a dispatch still treats `completed` as stale,
  as it would without a restart. The time since the last command includes the downtime,
  so an unconfirmed room that the robot is not cleaning can be redispatched on the first
  tick, within the normal retry budget. A restored waiting start is released once the
  tanks and robot are ready. When robot commands are disabled the restored queue does not
  reconcile; a waiting start can still be canceled, while a running queue keeps its state
  until commands are allowed again. Unreadable or invalid stored data logs a warning and
  starts an empty queue instead of failing setup. Removing the config entry deletes its
  store. The `recent_activity` audit buffer is not stored and is still cleared by a
  restart or reload.
- Test implication: round-trip serialization including tracking, invalid stored data, a
  restored running queue completing and dispatching from observed state, a restored
  waiting start released by the interval, save delay, unload flush, options reload, and
  store removal with the entry.

### Start Provenance

- Confidence: `Observed`: queue history alone cannot identify who requested a start.
- `get_runtime_status.recent_activity` retains the last 100 audit entries until
  integration reload/restart. Entries correlate queue mutations, robot commands,
  reconcile decisions and observed task transitions with context/user/parent IDs.
- `accepted` means the HA service returned successfully, not that cleaning started.
  Direct HA robot calls with explicit entity targets are recorded as `observed_request`.
  User context, parent context and automatic reconcile are distinguished without
  assuming that every parent context is an automation. Use parent IDs with HA traces.
- Physical buttons and vendor-app calls do not produce HA service events. Task
  observations reveal the transition but cannot establish its source.
- To retain audit entries in HA logs across restarts, configure
  `logger.logs.custom_components.ha_dreame.audit: info`. No arbitrary command payloads
  or exception messages are recorded. Context/user IDs are local diagnostic metadata.

### Stale Completion Status After Dispatch

- Confidence: `Observed`
- Behavior: `task_status=completed` can remain visible immediately after dispatch.
- Controller implication: do not complete a queue item until a non-completed task status has been
  seen after dispatch.
- Test implication: cover stale-completed-at-dispatch as a non-completion state.

### Post-Run Completion Can Be Missed Without An In-Run Reconcile Tick

- Confidence: `Observed`
- Behavior: during a command-gated alpha smoke test with automatic reconciliation disabled, a room
  can finish successfully and the robot can return to a dock/prep state while the HA Dreame runtime
  still has `task_status_cleared_since_dispatch=false`. A later reconcile evaluation then sees
  `task_status=completed` but ignores it as potentially stale, leaving the standalone queue in
  `running` even though the robot is done.
- Controller implication: command-smoke runbooks need either an in-run reconcile tick or an explicit
  safe post-run completion path. Automatic reconciliation should react to a task-status state
  change instead of relying only on its polling interval. It must still avoid accepting stale
  `task_status=completed` immediately after dispatch and must serialize event and interval passes.
- Test implication: cover post-run `completed` plus dock/prep state after a successful room run when
  no earlier reconcile tick set `task_status_cleared_since_dispatch`. Cover a brief valid completion
  pulse between interval ticks and simultaneous event/interval reconciliation.
- Resolution: commands without automatic reconciliation left every started queue stuck on its
  first room, so that mode was removed. Automatic reconciliation (interval tick plus task-status
  and current-room listeners) now runs whenever `allow_robot_commands` is enabled; the separate
  `auto_reconcile_enabled` option and the manual `apply_reconcile` stepping service are gone.
  Config entry migration 1.2 drops the stale option, so an entry that had commands allowed with
  automatic reconciliation off now reconciles automatically.

### Transient Runtime Unavailability Is Inconclusive

- Confidence: `Observed`
- Behavior: a cloud-backed Dreame update can temporarily make the vacuum and companion entities
  unavailable during an otherwise successful room run.
- Controller implication: missing, `unknown`, or `unavailable` vacuum state must hold the current
  queue item without redispatching, consuming retry budget, or marking the queue `out_of_sync`.
  Once the expected active room is confirmed again, clear retry attempts left by the transient
  outage. A valid cleared-since-dispatch `task_status=completed` remains authoritative even if the
  high-level vacuum state is unavailable.
- Test implication: cover unavailable observations at an exhausted retry count, completion during
  vacuum unavailability, active-room recovery resetting retries, and wrong-room activity preserving
  its retry history.

### Auto-Emptying Is Post-Run Maintenance

- Confidence: `Observed`
- Behavior: after room cleaning, the detailed robot state can report `auto_emptying` while the
  high-level vacuum is docked and task completion is still settling.
- Controller implication: treat auto-emptying as post-run maintenance that waits for task lifecycle
  completion. Do not classify it as resumable dock preparation, retry the room, or send
  `vacuum.start`, even when stale pause attributes are present. Persist that post-run hold only
  after the current queue room has been positively confirmed active; auto-emptying left over from a
  preceding room must not become sticky for the newly dispatched item.
- Test implication: cover auto-emptying as a separate post-run observation and verify that it cannot
  produce resume, redispatch, or terminal queue decisions. Also cover completion dispatch while the
  preceding room still reports auto-emptying.

### Recoverable Robot Errors

- Confidence: `Observed`
- Behavior: some robot error states indicate user-action recovery, such as tank or maintenance
  handling, rather than terminal queue failure.
- Controller implication: preserve the queue run and avoid consuming retry budget until recovery is
  impossible or explicitly timed out.
- Test implication: cover recoverable errors as hold states, not immediate `out_of_sync`.

### Interrupted Room Runs Can Resume After User Action

- Confidence: `Observed`
- Behavior: during an active room run, Dreame can enter a paused or error state such as
  `vacuum_state=paused`, `vacuum_state=error`, `task_status=room_cleaning_paused`, or a recoverable
  `sensor.<robot>_error` value. After the operator fixes the physical issue and presses Continue in
  Dreame, the same room run can resume, progress can continue, and `task_status=completed` can later
  finish the HA Dreame queue item correctly.
- Controller implication: paused/error states during an active room queue should be shown as
  operator-action interruptions, not as ordinary running and not as automatic retry conditions. A
  command-gated Continue control can map to Home Assistant `vacuum.start`; an End control can use the
  existing queue cancel path.
- Test implication: cover interrupted room runs as wait states, cover command-gated manual resume,
  and cover UI controls for Continue/End during interrupted active runs.

### Dock Wash Pause Can Hide Behind High-Level Cleaning State

- Confidence: `Observed`
- Behavior: the high-level vacuum state can still report active cleaning while dock wash is paused.
- Behavior: the detailed `washing_paused` and wash-base `paused` states can be a sub-second pulse.
  After that pulse, the detailed states can return to `washing` while the vacuum attributes continue
  to report `paused=true`, `running=false`, and an active wash phase.
- Controller implication: include detailed robot state and self-wash-base status in reconciliation.
  Use the durable vacuum pause attributes as fallback evidence when the detailed pause pulse falls
  between reconciliation ticks.
  Resume attempts should wait until blocking refill or tank conditions are cleared.
  When resume is requested, call Home Assistant's `vacuum.start` service for the configured vacuum.
- Test implication: cover paused dock wash with high-level `cleaning` as a recoverable hold, including
  refill recovery after the detailed pause signals have already returned to `washing`.

### Current Room Is Noisy During Transitions

- Confidence: `Observed`
- Behavior: `current_room` can report a transit/base/adjacent room during dispatch, dock prep, or
  traversal before the robot reaches the intended room.
- Controller implication: do not treat early room mismatch as proof of wrong-room cleaning without
  supporting progress and activity context.
- Test implication: cover early mismatch at zero or unavailable progress as non-fatal.

### Current Room Can Lag Until Long After Cleaning Has Started

- Confidence: `Observed` (2027-01-01)
- Behavior: with a slow cloud, `current_room` kept showing the dock's room for a minute after the
  robot had started cleaning another room with progress above zero. Progress 19 was reported 35
  seconds before the room changed. A short outage also re-announces the old room, so the sensor's
  change time does not tell a fresh value from a stale one.
- Controller implication: remember the room the robot reported when the queued room was first
  dispatched. Seeing that same room is no evidence of wrong-room cleaning, at any progress: hold,
  without redispatching and without using the retry budget. Another room than the start room is
  still judged by the mismatch rules. If the task completes without the queued room ever being
  confirmed, the queue still becomes `out_of_sync` rather than credit the room.
- Test implication: cover the start room at unknown, low and high progress, a re-announced start
  room after an outage, a third room, and completion in the start room.

### A Zone Is Recognized By Its Task

- Confidence: `Observed` (2027-01-01) for one zone alone in the queue, started from the dock.
- Behavior: `vacuum_clean_zone` reports `task_status=zone_cleaning`. The robot may cross several
  rooms, so `current_room` says nothing about a zone. `dreame_vacuum` sets the status itself when
  it sends the command, before the robot has answered.
- Controller implication: confirm a queued zone from `zone_cleaning` while the vacuum is cleaning,
  but only after one dispatch retry interval. Another active task is a mismatch. A completion
  without that confirmation becomes `out_of_sync`, because nothing else can tell whether the zone
  was cleaned. Per-segment custom cleaning does not apply to a zone and is left out.
- Test implication: cover confirmation in any room, the first seconds after dispatch, a replayed
  completion, a foreign task, dock prep, pause, and a zone between two rooms.

### The Next Item Can Be Sent While The Robot Heads Home

- Confidence: `Observed` (2027-01-01) for zone to zone; rooms follow the same rule but have not
  been observed.
- Behavior: every start from the dock with the mop in use begins with a mop wash of two to three
  minutes, however little was mopped. The robot's "wash by area / time / room" setting only applies
  within one job, and each queue item is its own job.
- Behavior: a job that is done reports progress 100 and state `returning` while `task_status` still
  names the job; `completed` follows only in the dock. All 20 finished jobs over ten days looked
  like this. A return to wash mid-job reported `returning_to_wash` and progress 95.
- Behavior: a command sent in that moment is accepted. The robot turned around, did not wash, and
  was cleaning the next zone 20 seconds later. Two seconds after the command `task_status` showed
  `completed` for the old job for about two seconds.
- Behavior: with self-clean turned off, or in `sweeping` mode, the robot also leaves the dock
  without washing. With self-clean off it still washed after the job.
- Controller implication: when a confirmed item reports this, complete it and send the next one if
  the robot's own wash setting allows (`wash_policy.py`): by area until the area since the last
  wash reaches the limit, by room only for zones, always when sweeping or when self-clean is off.
  Anything unknown, another cleaning mode, or stored room settings goes by the dock as before. The
  area is checked after each item, so the last one can pass the limit.
- Controller implication: never credit a completion within one retry interval of a command, not
  even for a confirmed room: a room sent to where the robot already is confirms at once.
- Test implication: cover progress below 100, `returning_to_wash`, problems, an unconfirmed item,
  the replayed completion, the area limit over several items, a mode change, and the last item.

### Low Positive Progress Can Still Be Transition Noise

- Confidence: `Observed`
- Behavior: low non-zero progress can appear while `current_room` still reports a different room,
  then self-correct.
- Controller implication: never redispatch on a mismatch before one retry interval has passed
  since the command, wait while progress is zero, and never redispatch once the queued room was
  confirmed active.
- Test implication: cover low-progress mismatch as wait/reconcile, not immediate retry.

### Late Room Flips Near Completion

- Confidence: `Observed`
- Behavior: `current_room` can flip near completion even while the robot is finishing the intended
  work.
- Controller implication: once the queued room was confirmed active, never act on a room mismatch
  at any progress; redispatching an already-cleaning robot only resets its target. If the queued
  room was never confirmed, high progress in another room is takeover evidence and the queue must
  become `out_of_sync` rather than claim completion.
- Test implication: cover confirmed room flips at unknown, low and high progress as
  non-redispatch behavior and unconfirmed high-progress mismatches as `out_of_sync`.

### Cancel During Dock Preparation May Not Stop The Pending Task

- Confidence: `Observed`
- Behavior: `vacuum.return_to_base` can report success while the robot is already docked preparing a
  room task, yet that canceled task can leave the dock and continue seconds later.
- Controller implication: cancellation, and skipping the final room, must explicitly stop the
  active/pending task before sending the robot to base. A new queue must not dispatch while the previous task status remains active.
- Controller implication: active wrong-room redispatch must respect the normal retry budget, and a
  completed task may complete a queued room only when the observed room matches or the queued room
  was confirmed active earlier in the run.
- Test implication: cover stop-before-return cancellation, active-task start rejection, bounded
  wrong-room retries, and unconfirmed wrong-room completion.

### Progress Is Job-Level And Secondary

- Confidence: `Observed`
- Behavior: progress can be job-level rather than room-level, and may jump or reset between phases.
- Controller implication: never complete a room from progress alone. Use progress only with task
  status, robot state, error state, and dispatch context.
- Test implication: progress-only completion should be rejected.

### Post-Run Maintenance States Are Not Queue Failures By Default

- Confidence: `Observed`
- Behavior: maintenance prompts can appear after a completed run.
- Controller implication: classify post-run maintenance separately from queue execution failure.
- Test implication: cover post-completion maintenance as completed-with-maintenance, not failed.

### Adding After A Terminal Queue Starts Fresh

- Confidence: `Observed`
- Behavior: after a queue reaches a terminal state such as `completed`, `canceled`, `out_of_sync`,
  or `blocked`, adding a new room is intended to begin a fresh pending queue rather than append to
  stale terminal items.
- Controller implication: reset queue run metadata and stale items before accepting the new pending
  room. After `out_of_sync` or `blocked`, keep the `needs_attention` room: the robot may still be
  cleaning it after a false alarm, and dropping it hides the only trace of that work. Also keep the
  untouched `pending` rooms the failed run left behind, so they can still run; the new room is
  appended after them and inherits the last remaining room's overrides like any appended room
  (with no remaining rooms it inherits nothing). Drop the review room again once a later run
  reaches a terminal state that is not a failure.
- Run remaining: a user interface can offer "Run remaining" next to Reset while a failed queue has
  pending rooms. It calls `start_queue`, which starts the first pending room under the normal Start rules,
  including the tank wait, and keeps the `needs_attention` row visible as history in that run.
- Test implication: cover add-room behavior after each terminal run state, that review and
  remaining rooms survive one add after a failed run but not after a later completed run, and
  starting the remaining rooms from `out_of_sync` and `blocked`.

### Cloud Reconnect Can Replay The Previous Completion Right After Dispatch

- Confidence: `Observed`
- Behavior: during unstable cloud connectivity the vacuum briefly turns `unavailable`. Right after it
  returns, and seconds after the next room was dispatched and briefly showed `room_cleaning`, the
  integration can report `docked` with `task_status=completed` and a stale current room from an
  earlier task. A few seconds later the robot reports `cleaning` in the dispatched room again.
- Controller implication: a completion without active-room confirmation, whether the observed room
  is wrong or unknown, is inconclusive until one dispatch retry interval has passed since the command. Hold instead of
  marking the queue `out_of_sync`; a persistent foreign completion still ends the run after that.
- Test implication: cover an unconfirmed wrong-room completion inside and after the retry interval.

### Route Error Ends The Robot Task And Leaves A Blocked Queue

- Confidence: `Observed`
- Behavior: when the robot cannot reach the dispatched room (for example a closed door), `vacuum.<robot>`
  briefly enters `error` with error code `route`, `sensor.<robot>_task_status` turns `completed`
  while the robot is still in another room, and the robot returns to base on its own.
- Controller implication: the queue moves to terminal `blocked` and the current item to
  `needs_attention`. A user interface must always offer a reset (`clear_pending_queue`) that returns the
  queue to an empty `idle` state without sending a robot command. Before this was added, the only
  way out was to add a room, which was not discoverable. When untouched rooms remain pending, the
  user interface should also offer "Run remaining" (see Adding After A Terminal Queue).
- Test implication: failure states (`blocked`, `out_of_sync`) always expose the reset control,
  which stays available when robot commands are disabled, plus a command-gated Run remaining
  control only while pending rooms exist.

### Queue Editing Preserves Visible And Previous Settings

- Confidence: `Observed`
- Behavior: a room added to a non-terminal queue inherits the previous queue item's overrides
  unless explicit overrides are supplied. A field without a stored override is not sent at
  dispatch, so the robot keeps its own current setting for it.
- Controller implication: copy the latest item's overrides when appending a room, and do not carry
  overrides across a terminal queue reset. An override control without a stored value shows
  `Default` rather than a made-up level. Its first click advances from `Default` to the field's
  first option, and stepping past the last option returns the field to `Default` by leaving it out
  of the item's overrides (`update_queue_item_overrides` replaces the whole dict).
- Test implication: cover `Default` and the first click for missing overrides, the step back to
  `Default`, inherited overrides for appended rooms, explicit empty overrides, and fresh queues
  after terminal states.

### Mop Remove/Install Transitions Are In-Run Maintenance

- Confidence: `Observed`
- Behavior: during a room run, Dreame can report mop maintenance transitions such as
  `task_status=returning_to_remove_mop`, `task_status=returning_to_install_mop`,
  `state=returning_remove_mop`, and `state=returning_install_mop`. The high-level vacuum state can
  briefly become `docked` or report a different current room while the robot is still expected to
  resume and finish the same room flow.
- Controller implication: treat mop remove/install return states as expected in-run maintenance.
  Do not consume normal dispatch retry budget or trigger active-room mismatch redispatch while these
  states are active unless a blocking error is present.
- Test implication: cover mop remove/install transitions as wait states, not `out_of_sync` or retry
  states.

### Runtime Tuning Entities May Become Unavailable During Active Runs

- Confidence: `Observed`
- Behavior: some tuning/select entities can become unavailable while advanced robot modes are active.
- Controller implication: command planning should not assume those entities remain available during
  execution. Apply runtime options before dispatch when possible, and provide fallback behavior.
- Test implication: cover unavailable tuning entity paths before command dispatch logic is added.

### Cleaning Profile Sentinel Values

- Confidence: `Observed`
- Behavior: queue overrides have used sentinel values to represent disabled cleaning branches:
  `water_volume <= 0` means vacuum-only intent, and `suction_level < 0` means mop-only intent.
- Controller implication: profile derivation must resolve a single cleaning mode before dispatch
  and must reject profiles where both vacuuming and mopping are disabled.
- Test implication: cover vacuum-only, mop-only, combined, and invalid disabled-both profiles in
  the pure profile core before command dispatch logic is added.

### Custom Cleaning Is Not Safe As A Generic Dispatch Step

- Confidence: `Observed`
- Behavior: forcing a custom-cleaning profile immediately before room dispatch can fail while the
  robot is active or preparing to run, and it may still not enforce vacuum-only intent reliably.
- Controller implication: ordinary queue dispatch should prefer resolved mode and runtime property
  planning over unconditional custom-cleaning calls. Reserve custom-cleaning commands for explicit
  advanced map overrides once command dispatch is implemented and guarded.
- Test implication: command-planning tests should distinguish ordinary profile derivation from
  explicit advanced custom-cleaning requests.

### App-Started Runs Leave The Global Cleaning Mode Behind

- Confidence: `Observed`
- Behavior: the cleaning mode (`select.<robot>_cleaning_mode`) is a global robot setting, not a
  per-task value. A mop-only zone clean started from the Dreame app leaves it on `mopping` after
  the run. In that mode `select.<robot>_suction_level` becomes `unavailable` and the vacuum's
  suction level list is empty.
- Controller implication: `vacuum_clean_segment` suction and water values do not change the mode.
  Dispatch must switch the cleaning mode to the resolved queue profile first when the observed
  mode does not satisfy it. `mopping_after_sweeping` satisfies a combined profile. An unavailable
  or unknown mode is left untouched.
- User interface implication: running suction controls disappear while the suction select is unavailable.
- Test implication: cover mode switching before segment dispatch for queue start, skip and
  next-room reconcile paths.

## Known Pitfalls

1. `task_status` alone is insufficient.
2. `current_room` alone is insufficient.
3. Progress alone is insufficient.
4. Dock and wash states can look stuck while still recoverable.
5. Recoverable operator states should not immediately consume retry budget.
6. Custom-cleaning commands should not be used as an unconditional dispatch prelude.
7. New runtime behavior must default to read-only / command-disabled while old and new controllers run in parallel.
8. Active robot command dispatch must require explicit operator enablement.
9. Mop remove/install transitions can briefly look like dispatch failure but are normal in-run maintenance.
10. A polling interval can miss short task-status transitions; completion handling must be event-aware.
11. Missing cloud-backed robot state is absence of evidence, not evidence that dispatch failed.
12. Auto-emptying is post-run maintenance and must not enter resumable dock-prep logic.
13. The robot cleaning mode is global and can be left on mop-only by an app-started run.

## Experiment Protocol

When running a planned manual test, record:

1. Start and end window.
2. Intended queue or app action.
3. Manual intervention such as pause, refill, stop, or resume.
4. Final outcome.
5. Generic signal timeline for the canonical signals above.
6. Controller implication.
7. Follow-up tests or code tasks.

## Evidence Log Template

```markdown
### YYYY-MM-DD - <test name>
- Confidence:
- Setup:
- Expected:
- Observed timeline:
  - t0:
  - t1:
- Outcome:
- Controller implication:
- Follow-up tests:
```

### 2026-06-27 - Command-Gated Two-Room Queue With Auto Reconcile

- Confidence: `Observed`
- Setup: standalone `ha_dreame` queue with robot commands and automatic reconciliation enabled;
  two rooms queued through the new integration.
- Expected: first room completes, second room dispatches, final queue state is `completed`.
- Observed timeline:
  - t0: queue entered `running`; first room was active and second room was pending.
  - t1: first room progress reached the high nineties and stayed there for several minutes while
    cleaned area and elapsed cleaning time still changed.
  - t2: near first-room completion, `current_room` flipped through other room names/ids and progress
    briefly reset to `0`, then later reported `100` while task status still indicated room cleaning.
  - t3: once `task_status=completed` arrived, the queue marked the first room completed and
    dispatched the second room.
  - t4: after the second room completed, the standalone queue reached `completed`; post-run washing
    left the high-level vacuum state looking active without changing the completed queue state.
- Outcome: successful two-room queue completion with no `out_of_sync` or `blocked` terminal state.
- Controller implication: keep completion gated on task lifecycle rather than progress; tolerate
  late `current_room` flips and post-run dock/wash states after the queue is complete.
- Follow-up tests: add an end-to-end reconcile test covering late room flips plus progress
  `95 -> 0 -> 100` before `task_status=completed`, followed by post-completion washing.

### 2026-07-11 - Low-Water Dock Pause Between Reconcile Ticks

- Confidence: `Observed`
- Setup: one active room queue with robot commands and automatic reconciliation enabled; clean-water
  refill performed after a dock wash stopped for low water.
- Expected: clearing the water condition resumes the same active room automatically.
- Observed timeline:
  - t0: the robot reported a clean-water error during dock preparation.
  - t1: detailed robot and wash-base sensors reported a paused wash for less than one second, then
    returned to `washing`.
  - t2: the error cleared and the clean-water tank reported `installed`.
  - t3: the vacuum entity still reported `paused=true` and `running=false`, but reconciliation saw
    only the non-paused detailed states and issued no resume command.
- Outcome: the queue remained running at zero progress until manual recovery.
- Controller implication: durable vacuum pause attributes must supplement transient detailed pause
  states before refill recovery is evaluated.
- Follow-up tests: cover the full signal transition and verify exactly one recovery start intent is
  produced after the tank becomes ready.

### 2026-07-26 - Transient Cloud Outage Around Room Completion

- Confidence: `Observed`
- Setup: two-room standalone queue with robot commands and automatic reconciliation enabled.
- Expected: the first successful room completes and the second room dispatches.
- Observed timeline:
  - t0: the first room was confirmed active and progressed to completion.
  - t1: multiple brief cloud update timeouts made the vacuum and companion entities unavailable.
  - t2: interval reconciliation treated missing state as dispatch failure and consumed the retry
    budget even though the expected room had been active.
  - t3: the robot docked and entered auto-emptying; `task_status=completed` was visible for roughly
    one second between 20-second reconciliation ticks.
  - t4: the next interval saw a non-completed task value and exhausted retry history, leaving the
    queue `out_of_sync`; the second room was never dispatched.
- Outcome: physical cleaning of the first room succeeded, but orchestration failed because transient
  absence and a missed completion pulse were interpreted as command failure.
- Controller implication: unavailable observations must hold without retries; confirmed matching
  activity must reset old retries; auto-emptying must be a non-resumable post-run hold; task
  completion needs a serialized state-change reconcile path in addition to interval polling.
  Post-run maintenance memory must be scoped to an actively confirmed current queue item so that
  lingering maintenance cannot attach to the next room.
- Follow-up tests: cover outage recovery, a completion pulse between ticks, auto-emptying with stale
  pause attributes, and simultaneous completion-event/interval reconciliation with exactly one next
  room dispatch.

### 2026-08-01 - Canceled Dock-Prep Task Continued Into The Next Queue

- Confidence: `Observed`
- Setup: one room task was canceled during dock preparation; a different room was queued shortly
  afterward with robot commands and automatic reconciliation enabled.
- Expected: the canceled task stops, then the new room is dispatched and confirmed active.
- Observed timeline:
  - t0: the first queue became `canceled` while the robot briefly reported docked.
  - t1: roughly two seconds later, before the second room was queued, the robot resumed the first
    room task.
  - t2: the second queue dispatched while the previous task still reported room cleaning. Its target
    segment changed to the second room, but physical position and cleaning remained in the first.
  - t3: automatic reconciliation redispatched the second room every retry interval; progress reset
    repeatedly and the retry count exceeded the configured maximum.
  - t4: at high progress, the late-flip guard held the mismatch. Completion then falsely completed
    the second queue even though its room had never been confirmed active.
- Outcome: the map simultaneously showed the requested second room highlighted and the robot path
  in the first room; the queue credited the wrong room.
- Controller implication: stop before return-to-base on cancel, reject a new start until the prior
  task settles, cap active mismatch retries, distinguish confirmed late flips from unconfirmed
  wrong-room runs, and reject unconfirmed mismatched completion.
- Follow-up tests: retain end-to-end coverage for the cancel/start race and each independent safety
  gate so later reconciliation tuning cannot reintroduce false room completion.

### 2026-09-05 - Idle Queue While Previous Robot Task Was Returning

- Confidence: `Observed`
- Setup: a room remained pending in an idle queue after repeated start attempts near the end of an
  earlier robot task.
- Expected: the card clearly distinguishes queued rooms from an active run and prevents Start while
  the robot is still occupied by the previous task.
- Observed timeline:
  - t0: the queue was idle with one pending room while the vacuum was returning and task status
    still indicated room cleaning.
  - t1: the card presented the queue as ready and left Start enabled.
  - t2: each click reached the backend safety guard and failed before any robot command was sent.
  - t3: after the robot docked, task status became completed and the control window became ready.
- Outcome: no duplicate robot command was sent, but every rejected click discarded the user's start
  intent. The pending queue then looked like an accepted run even though nothing would start it.
- Controller implication: do not retain a deferred start intent. Keep Start disabled while the
  previous task is active or the robot is unavailable, then enable it when the robot is ready. A
  pending room remains editable and is labeled `Queued`; it must never imply that a later start has
  already been authorized. Rooms can still be appended while this integration's queue is running.
- Follow-up tests: retain backend rejection coverage and frontend coverage for returning,
  unavailable, ready, and queued states.

### 2026-09-13 - Completion-to-Next-Room Status Race

- Confidence: `Observed`
- Setup: a two-room standalone queue completed its first room and immediately dispatched the next.
- Observed timeline:
  - t0: the robot reported the first room as completed.
  - t1: the controller selected the next queued room, while the robot emitted late lifecycle
    updates for the just-finished room during command dispatch.
  - t2: status and command diagnostics temporarily associated those updates with the completed room,
    making the queue appear to be cleaning the prior room while the robot prepared the next one.
- Outcome: the next-room command targeted the correct room, but the transition was not atomically
  visible to synchronous observers.
- Controller implication: commit the next queue item and fresh run tracking before issuing its robot
  command; if that command is rejected, restore the previous queue and tracking state. This keeps
  UI, audit records, and task-status observers aligned with the command being sent.
- Follow-up tests: verify synchronous service observers see the next item, and retain rollback
  coverage for a rejected dispatch.

### 2026-09-23 - Current Room Changes While Returning To Dock

- Confidence: `Observed`
- Setup: a multi-room queue completed its first room and then returned to a dock located in a
  different room.
- Observed timeline:
  - t0: HA history showed the requested room while `vacuum.<robot>` was cleaning.
  - t1: as the robot returned, the current-room sensor changed to rooms along the return route and
    finally reported the dock's room when `task_status` became `completed`.
  - t2: completion reconciliation compared only the final room with the requested room; the
    in-run confirmation flag had not been latched, so the queue became `out_of_sync` and marked
    untouched rooms canceled.
- Controller implication: reconcile immediately on current-room sensor changes while the vacuum is
  cleaning and latch a matching room confirmation for the active queue item. Keep that evidence
  when the robot leaves the room. If completion remains genuinely uncertain, mark only the active
  room `needs_attention` and leave later rooms pending behind the terminal queue stop.
- Follow-up tests: cover room match during cleaning followed by a different room while returning,
  terminal completion after the return, audit capture of the confirmation, and preservation of
  untouched pending items on an out-of-sync result.

### 2026-11-01 - Queue Mopped Only After An App Mop-Only Zone Clean

- Confidence: `Observed`
- Setup: a mop-only zone clean was run three times from the Dreame app, then a combined
  vacuum-and-mop queue was started from the HA card.
- Observed timeline:
  - t0: after the app runs, `select.<robot>_cleaning_mode` stayed `mopping` and
    `select.<robot>_suction_level` was `unavailable`.
  - t1: queue start dispatched `vacuum_clean_segment` with no mode change; `task_status` went to
    `room_cleaning` but the robot did not vacuum.
  - t2: the running card lost its suction control because the suction select was unavailable.
- Controller implication: dispatch now plans a cleaning-mode select call before the room starts.
- Follow-up tests: dispatch plan, start queue and next-room reconcile mode-switch coverage.

## Open Questions

1. Under what conditions does a multi-room app run return for a mid-job wash?
2. Can cleaned area and progress predict imminent wash return reliably enough to help queue timing?
3. Which detailed state sequence always means it is safe to dispatch the next room?
4. Which error codes are recoverable hold states versus terminal failures?
