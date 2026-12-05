#!/bin/bash
# Check migration recovery coverage; verify the exact same-run archive when supplied.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 1
[[ ( $# == 1 || $# == 2 ) && "$1" =~ ^[1-9][0-9]*$ ]] || exit 2
backup_config=""
if [[ $# == 2 ]]; then
  [[ "$2" == *:* && -r "${FORGE_LOCK_FILE:-}" ]] || exit 2
  expected="$(printf 'migration_backup\t%s\t%s' "$1" "$2")"
  [[ "$(grep -Fxc -- "$expected" "$FORGE_LOCK_FILE")" == 1 ]] || {
    printf 'ERROR: migration archive not recorded in the active run\n' >&2
    exit 1
  }
  backup_config="$(pvesm extractconfig "$2")" || exit $?
  [[ -n "$backup_config" ]] || exit 1
fi
VMID="$1" BACKUP_CONFIG="$backup_config" perl -MPVE::LXC::Config -e '
  use strict;
  use warnings;
  my $id = $ENV{VMID};
  my $current = PVE::LXC::Config->load_config($id);
  die "Cannot inspect migration recovery coverage\n" unless ref($current) eq "HASH";
  die "Migration recovery cannot destroy existing snapshots\n" if keys %{$current->{snapshots} // {}};
  die "Pending LXC configuration requires administrator review\n" if keys %{$current->{pending} // {}};

  sub covered_mounts {
    my ($conf) = @_;
    die "Custom LXC configuration is outside migration recovery coverage\n"
      if @{$conf->{lxc} // []};
    die "Unused volumes or device mappings require administrator review\n"
      if grep { /^(?:unused|dev)\d+$/ } keys %$conf;
    die "Missing root volume\n" unless defined $conf->{rootfs};
    my %volumes;
    for my $key (grep { $_ eq "rootfs" || /^mp\d+$/ } keys %$conf) {
      my $mp = PVE::LXC::Config->parse_volume($key, $conf->{$key});
      die "Mount $key is outside migration recovery coverage\n"
        unless $mp->{type} eq "volume"
          && ($key eq "rootfs" || PVE::LXC::Config->mountpoint_backup_enabled($key, $mp));
      $volumes{$key} = $mp->{volume};
    }
    return \%volumes;
  }

  my $live = covered_mounts($current);
  if (length $ENV{BACKUP_CONFIG}) {
    my $archive = PVE::LXC::Config::parse_pct_config("/etc/pve/lxc/$id.conf", $ENV{BACKUP_CONFIG}, 1);
    die "Cannot inspect migration archive configuration\n" unless ref($archive) eq "HASH";
    my $saved = covered_mounts($archive);
    die "Migration archive mount set changed\n" unless keys(%$live) == keys(%$saved);
    for my $key (keys %$live) {
      die "Mount $key changed since the recovery archive\n"
        unless defined($saved->{$key}) && $saved->{$key} eq $live->{$key};
    }
  }
  print "migration_recovery_coverage=verified\n";
'
