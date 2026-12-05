#!/bin/bash
# Verify that the exact recovery archive covers the configured guest storage.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 1
[[ $# == 2 && "$1" =~ ^[1-9][0-9]*$ && "$2" == *:* ]] || exit 2
backup_config="$(pvesm extractconfig "$2")" || exit $?
VMID="$1" BACKUP_CONFIG="$backup_config" perl -MPVE::LXC::Config -e '
  use strict;
  use warnings;
  my $id = $ENV{VMID};
  my $archive = PVE::LXC::Config::parse_pct_config("/etc/pve/lxc/$id.conf", $ENV{BACKUP_CONFIG}, 1);
  my $current = PVE::LXC::Config->load_config($id);
  die "Cannot inspect migration recovery coverage\n" unless ref($archive) eq "HASH" && ref($current) eq "HASH";
  die "Migration recovery cannot destroy existing snapshots\n" if keys %{$current->{snapshots} // {}};
  die "Pending LXC configuration requires administrator review\n" if keys %{$current->{pending} // {}};
  for my $conf ($current, $archive) {
    die "Custom LXC configuration is outside migration recovery coverage\n"
      if ${$conf->{lxc} // []};
    die "Missing root volume\n" unless defined $conf->{rootfs};
    for my $key (grep { $_ eq "rootfs" || /^mp\d+$/ } keys %$conf) {
      my $mp = PVE::LXC::Config->parse_volume($key, $conf->{$key});
      die "Mount $key is outside migration recovery coverage\n"
        unless $mp->{type} eq "volume"
          && ($key eq "rootfs" || PVE::LXC::Config->mountpoint_backup_enabled($key, $mp));
      my $other = $conf == $current ? $archive : $current;
      die "Mount $key missing from migration recovery coverage\n" unless defined $other->{$key};
      my $previous = PVE::LXC::Config->parse_volume($key, $other->{$key});
      die "Mount $key changed since the recovery archive\n"
        unless $previous->{type} eq "volume" && $previous->{volume} eq $mp->{volume};
    }
  }
  print "migration_recovery_coverage=verified\n";
'
