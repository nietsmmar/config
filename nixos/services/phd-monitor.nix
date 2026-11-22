{ config, pkgs, ... }:

let
  phd-monitor = pkgs.writeShellScriptBin "phd-monitor" ''
    exec ${pkgs.python3}/bin/python3 ${./phd-monitor.py} "$@"
  '';
in
{
  users.groups.phd-monitor = { };
  users.users.phd-monitor = {
    isSystemUser = true;
    group = "phd-monitor";
  };

  environment.etc."phd-monitor.env.example".source = ./phd-monitor.env.example;
  environment.etc."phd-monitor.json".source = ./phd-monitor.json;
  environment.systemPackages = [ phd-monitor ];

  systemd.services.phd-monitor = {
    description = "Find matching PhD vacancies and report them to Slack";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    unitConfig = {
      ConditionPathExists = "/etc/phd-monitor.env";
      StartLimitIntervalSec = 0;
    };
    environment = {
      PHD_MONITOR_STATE_FILE = "/var/lib/phd-monitor/state.json";
      PHD_MONITOR_CONFIG_FILE = "/etc/phd-monitor.json";
    };
    serviceConfig = {
      Type = "oneshot";
      User = "phd-monitor";
      Group = "phd-monitor";
      EnvironmentFile = "/etc/phd-monitor.env";
      ExecStart = "${phd-monitor}/bin/phd-monitor";
      StateDirectory = "phd-monitor";
      StateDirectoryMode = "0750";
      Restart = "on-failure";
      RestartSec = "5m";
      TimeoutStartSec = "30m";
      NoNewPrivileges = true;
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
    };
  };

  systemd.timers.phd-monitor = {
    description = "Run Luca's PhD vacancy report every morning";
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 08:35:00 Europe/Berlin";
      Persistent = true;
      AccuracySec = "5m";
      RandomizedDelaySec = "5m";
      Unit = "phd-monitor.service";
    };
  };
}
