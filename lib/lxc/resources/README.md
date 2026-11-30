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

Application defaults remain in `../../applications/resources.sh`; free-space and memory preflight thresholds remain in `../../preflight/`. The update transaction retains ownership of backup, recovery and cleanup. Temporary and permanent operations deliberately retain different policies and failure semantics. No resource defaults, authorization rules, state records or recovery ordering are changed.
