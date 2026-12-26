# Optional Forge scheduling (F121 and CHK04)

The versioned templates are shipped **disabled**. Updating the checkout
does not copy or activate them. The administrator must explicitly install
and enable the desired timer. The [authorized-update timer](#authorization)
and the [daily advisory-check timer](#daily-advisory-check-and-notifications-chk04)
are independent; enabling one does not enable the other.

Scheduled messages and optional root-mail notifications use the same
validated `LANGUAGE=en|es` setting from `forge.conf`. Technical logs and
machine-readable result fields remain language-independent.

Scheduled **updates** additionally require at least one independently authorized
target in local `forge.conf`. Advisory checks have no installation authority.

## Authorization

Only `forge update scheduled` is used by the service:

```bash
SCHEDULED_UPDATE_HOST=false
SCHEDULED_UPDATE_LXC=""
```

Both defaults authorize nothing; `forge update scheduled` refuses execution.
The local administrator may set, for example, `SCHEDULED_UPDATE_LXC="107,audiobookshelf"`
to authorize exact VMIDs or hostnames (mixed lists are accepted). This is only
an example, not a recommendation to update those services unattended. Wildcards
are not accepted. Missing or ambiguous targets and duplicate resolved VMIDs
block the whole run before mutations. Non-template guests only; `EXCLUDE` still takes precedence.
`UPDATE_STOPPED_LXC=false` (default) excludes stopped guests; `true` permits
only authorized stopped guests to start temporarily and return to stopped
state. `UPDATE_HOST` does not widen the scheduled scope.
`SCHEDULED_UPDATE_HOST=true` explicitly authorizes a Proxmox host update;
host rollback is unsupported and no reboot is automatic.

The existing preflights, serial execution, backup/recovery, global flock,
error reporting and `LOG_KEEP` apply unchanged. An authorized LXC update may
still interrupt the service even if the VM itself remains running: eligibility
is not proof of inactivity. The final update report and history include only
the authorized host and LXCs, including any authorized targets that were skipped
or blocked. See [scheduled update results](../lib/cli/README.md#forge-update-scheduled).

## Install and activate, only after validating the maintenance window

The agreed maintenance window is **Saturday at 04:00 Europe/Madrid** (Friday
night), with `OnCalendar=Sat *-*-* 04:00:00 Europe/Madrid` in the versioned
timer. The explicit timezone keeps the intended Madrid local clock time across
daylight-saving changes, regardless of the Proxmox host timezone. Installing
or updating the Git checkout never enables the timer automatically.

After confirming the intended schedule and authorized targets, copy the two
versioned unit files to `/etc/systemd/system/` on the Proxmox host and run:

```bash
systemctl daemon-reload
systemd-analyze calendar 'Sat *-*-* 04:00:00 Europe/Madrid'
systemctl enable --now proxmox-forge-update.timer
systemctl list-timers --all --no-pager proxmox-forge-update.timer
```

No catch-up run is performed after downtime (`Persistent=false`). The
service itself is not enabled and starts only when triggered by the timer or
explicitly via `systemctl start`.

To disable future automatic runs:

```bash
systemctl disable --now proxmox-forge-update.timer
```

The timer does not change interactive `forge update all` output. Scheduled
stdout/stderr goes to `journalctl -u proxmox-forge-update.service --no-pager`,
while Forge writes its normal run and target logs. After completion,
`forge status` and `forge history` read the same F141/F228 records. During
an update, Forge's current global lock blocks other Forge commands, including
status/history; the journal and raw logs remain readable. Email notification
still requires `EMAIL_NOTIFICATIONS=true`; F237 applies `NOTIFY_SCHEDULED=all`
by default (including successful authorized scheduled runs), independently
of `NOTIFY_MANUAL=errors`. Setting `NOTIFY_SCHEDULED=none` suppresses it.
These options neither activate the timer nor authorize additional targets.

Do not force-stop an update merely to disconnect: the systemd service is
independent of SSH, but stopping the service can interrupt it.

## Daily advisory check and notifications (CHK04)

The separate `proxmox-forge-check.service` is a root, noninteractive oneshot
service that runs exactly:

```bash
forge check all --notify
```

It uses the same automatic check scope as the manual command: `UPDATE_HOST`,
`UPDATE_STOPPED_LXC`, `EXCLUDE` and enabled discovery stages. In particular,
if stopped guests are included by configuration, they can be started temporarily
and must be restored to stopped state. The scheduled update allowlist
(`SCHEDULED_UPDATE_HOST` and `SCHEDULED_UPDATE_LXC`) does not apply to checks
and is not modified. The check never installs updates, executes update hooks,
requests OS/resource authorization, creates backups, enables the update timer
or self-updates Forge.

The default check schedule is **every day at 08:00 Europe/Madrid**, with the
explicit timezone preserving local clock time across daylight-saving changes.
The timer is independent of the Saturday maintenance window. As with the update
timer, `Persistent=false` means missed occurrences during downtime are not
replayed. Both services use Forge's existing global non-blocking lock. If
another Forge command is active, the check exits nonzero without inspecting
targets or sending mail; there is no automatic retry after lock contention.
The next timer occurrence remains scheduled.

### Install the check units and enable the timer

For a fresh installation, after updating the Forge checkout, verify that
the effective configuration has `EMAIL_NOTIFICATIONS=true` to receive
availability emails. This setting is not required merely to run checks.
Install the new unit files (review any existing local units first rather than
overwriting customizations):

```bash
install -m 0644 /opt/proxmox-forge/systemd/proxmox-forge-check.service /etc/systemd/system/ &&
install -m 0644 /opt/proxmox-forge/systemd/proxmox-forge-check.timer /etc/systemd/system/ &&
systemctl daemon-reload &&
systemd-analyze verify /etc/systemd/system/proxmox-forge-check.service /etc/systemd/system/proxmox-forge-check.timer &&
systemd-analyze calendar '*-*-* 08:00:00 Europe/Madrid' &&
systemctl enable --now proxmox-forge-check.timer &&
systemctl list-timers --all --no-pager proxmox-forge-check.timer
```

Only the timer is enabled; the service is not independently enabled.
Installing the checkout or running `forge self-update` never installs or
enables either unit.

### Change the check schedule

Use a local timer drop-in rather than modifying the tracked source or the
installed vendor template:

```bash
SYSTEMD_EDITOR=joe systemctl edit proxmox-forge-check.timer
```

For example, to check every morning at 07:30 Madrid time, enter:

```ini
[Timer]
OnCalendar=
OnCalendar=*-*-* 07:30:00 Europe/Madrid
```

The empty assignment clears the inherited calendar; without it systemd
would retain both schedules. Validate the new expression with
`systemd-analyze calendar '*-*-* 07:30:00 Europe/Madrid'`. If the timer is
already enabled and running, reload and restart **only the check timer**:

```bash
systemctl daemon-reload &&
systemctl restart proxmox-forge-check.timer &&
systemctl list-timers --all --no-pager proxmox-forge-check.timer
```

### Test and inspect a check service run

Do not wait until the next scheduled occurrence to test email delivery.
Start the installed service directly and inspect its journal:

```bash
systemctl start proxmox-forge-check.service
journalctl -u proxmox-forge-check.service -n 100 --no-pager
```

The same `--notify` policy applies: exactly one availability email only
when confirmed updates exist and mail is enabled, including any incomplete
report warnings. A successful local mail submission is not verified inbox
delivery. A check with incomplete observations remains nonzero (systemd
reports a failed service) even if an email was successfully submitted. A
warning-only or no-update check does not send mail; a mail submission
failure is a journal warning, not a change to the check result. The
`NOTIFY_MANUAL` and `NOTIFY_SCHEDULED` update-result policies do not govern
the check. See [check notification semantics](../lib/cli/README.md#availability-notifications-chk03).

There is no update-history entry for a check. The service output and exit
status are in the systemd journal. To prevent future scheduled checks:

```bash
systemctl disable --now proxmox-forge-check.timer
```

Disabling the timer does not force-stop a running check. Allow an active
inspection to finish so any initially stopped guest is restored.
