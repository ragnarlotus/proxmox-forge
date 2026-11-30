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
2. The planner inspects eligible guests, including temporary startup of selected stopped guests where needed. A confirmed no-update decision bypasses resource authorization; insufficient availability evidence retains the protected workflow.
3. Official application defaults are compared with the current configuration. Stopped guests are returned to their initial state before consent. Manual interactive runs can authorize the required permanent increases; refusal, unavailable requirements or lack of interactive consent skips the affected guest.
4. The CLI validates and freezes the complete plan under the global lock. A persistent worker revalidates the handed-off plan and scope without asking again.

## Protected application and recovery

The LXC transaction rechecks requirements and establishes the same-run recovery archive before applying any planned resource changes. It applies authorized permanent increases first, then optional temporary CPU/RAM floors. Temporary cleanup restores the configuration immediately preceding those floors, including any completed permanent increases. Permanent storage growth is never a shrink operation.

On eligible update failure, recovery attempts to restore temporary limits before restoring the same-run archive. Because the archive predates permanent changes, completed authorized increases are reapplied after successful guest recovery; a failed reapplication is reported as a recovery failure. The original update error and exit status remain authoritative. See [LXC transaction](../README.md) and [backup and recovery](../../backup/README.md).
