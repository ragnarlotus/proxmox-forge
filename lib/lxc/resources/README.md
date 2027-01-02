# LXC resource management

The resource domain separates observation, authorization and protected changes:

| Component | Responsibility |
| --- | --- |
| `configuration.sh` | Read explicit and effective CPU, RAM and root volume limits. |
| `capacity.sh` | Read-only host CPU and available-memory checks for actual increases. |
| `requirements.sh` | Compare configured limits with official application requirements. |
| `plan.sh` | Inspect selected guests, restore their initial state, request consent and emit a plan. |
| `decisions.sh` | Validate the frozen plan, scope, target identity and authorized increases. |
| `temporary.sh` | Apply temporary CPU/RAM floors and restore the exact previous limits. |
| `permanent.sh` | Revalidate and apply explicitly approved increases, including storage growth. |

Application defaults remain in `../../applications/resources.sh`; free-space and memory preflight thresholds remain in `../../preflight/`. These are different measurements: application requirements compare configured CPU, RAM and rootfs capacity, while execution preflight checks actual available memory and free space.

## Planning and authorization

1. The CLI resolves the complete selected scope and checks recovery conflicts before resource planning.
2. The planner inspects eligible guests, including temporary startup of selected stopped guests where needed. It shares the inspection lifecycle helper in `lxc/checks/inspection.sh` with standalone advisory checks. Manual preflight reviews [distribution migration candidates](../os/README.md#os03-preflight-eligibility-and-authorization-boundary) before routine availability. OS03 freezes explicit consent and negative migration decisions after restoring initially stopped guests. An approved migration overrides routine no-op only after resource requirements are checked; a refusal of required resource increases still skips the guest. A confirmed no-update decision bypasses resource authorization; insufficient built-in availability evidence retains the protected workflow. The locked plan also carries the independent custom pre-update/update hook decision, based on local version evidence and the configured unknown-version policy.
3. Official application defaults are compared with the current configuration. Stopped guests are returned to their initial state before consent. Manual interactive runs can authorize the required permanent increases; refusal, unavailable requirements or lack of interactive consent skips the affected guest.
4. The CLI validates and freezes the complete plan under the global lock. A persistent worker revalidates the handed-off plan and scope without asking again.

### Internal requirement comparison

`lib/lxc/resources/requirements.sh VMID` compares official Community Scripts defaults with current `pct config --current 1` CPU, RAM and rootfs capacity (not free space or additional mount points). It returns one validated `resources=sufficient|insufficient` record on success, exit 2 for an inspected non-Community Scripts updater and exit 1 on detection/configuration errors. It is read-only and internal; the update CLI consumes its results before dispatch. The guest must be running for discovery.

### Internal authorization planning

`lib/lxc/resources/plan.sh manual|unattended VMID [VMID...]` accepts only canonical selected VMIDs after backup/recovery conflict checks. It validates the entire target set first. Originally stopped guests are started individually, inspected and returned to stopped state before consent is requested; a restoration failure aborts the plan. The read-only Python renderer `lib/ui/resource-table.py` displays only the deficient columns selected by Bash, using the existing language catalogue and exact resource units. Manual terminal sessions ask once per deficient guest, defaulting to refusal; unattended and noninteractive runs never authorize permanent increases. It emits a machine-readable ready/approved/skip decision with current and required limits where available. Only approved records contain nonzero increase values. No resource limits or application updates are changed here. The caller must discard the entire output on a nonzero planning exit and consume the complete frozen decisions before any updates; the CLI stores the validated plan in the locked run state and checks it again before dispatch.

## Protected application and recovery

The LXC transaction rechecks requirements and establishes the same-run recovery archive before applying any planned resource changes. It applies authorized permanent increases first, then optional temporary CPU/RAM floors. Temporary cleanup restores the configuration immediately preceding those floors, including any completed permanent increases. Permanent storage growth is never a shrink operation.

On eligible update failure, recovery attempts to restore temporary limits before restoring the same-run archive. Because the archive predates permanent changes, completed authorized increases are reapplied after successful guest recovery; a failed reapplication is reported as a recovery failure. The original update error and exit status remain authoritative. See [LXC transaction](../README.md) and [backup and recovery](../../backup/README.md).

### Internal permanent resource application

`lib/lxc/resources/permanent.sh VMID REQUIRED_CORES REQUIRED_RAM_MB REQUIRED_DISK_GIB APPROVED_CORES APPROVED_RAM_MB APPROVED_DISK_GIB MIN_HOST_FREE_MB` applies only explicit approved minimums (zero means no authorized increase). It uses the shared `lib/lxc/resources/configuration.sh` reader, rechecks all configured resources, blocks new unauthorized deficits, and validates host CPUs, available RAM and backing storage capacity before changing any resource. It uses absolute rootfs growth, never shrinks storage or lowers CPU/RAM, and verifies the resulting configuration. It must only be called inside a recovery-checked run with an applicable authorization record. Preflight failures exit 1 without mutation; possible partial mutations exit 3. Both resource adjustment helpers share explicit CPU/RAM configuration reading in `lib/lxc/resources/configuration.sh` and host CPU/RAM capacity checks in `lib/lxc/resources/capacity.sh`. Temporary adjustments still require explicit original limits for any requested dimension; only requirements/permanent inspection resolves implicit defaults and validates rootfs capacity. Ambiguous or invalid explicit limits block changes. Refused or unreadable requirements skip the entire guest update and appear in the existing final results.
