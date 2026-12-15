{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.skinCutter;

  # Python with everything the server needs (numpy/scipy/opencv/shapely/ezdxf)
  python = pkgs.python3.withPackages (ps:
    with ps; [
      numpy
      scipy
      opencv4
      shapely
      ezdxf
    ]);

  # the app itself lives in this repo: apps/skinCutter (must be tracked by git for flakes)
  src = ../../apps/skinCutter;
in {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    skinCutter.enable = lib.mkOption {
      default = false;
    };
    skinCutter.port = lib.mkOption {
      type = lib.types.port;
      default = 8460;
    };
    skinCutter.openFirewall = lib.mkOption {
      default = true; # reachable from phones / other PCs on the LAN
    };
  };

  config = lib.mkIf cfg.enable {
    # Actual content of the module goes here:

    systemd.services.skin-cutter = {
      description = "Skin cutter - laptop vinyl skin DXF generator";
      wantedBy = ["multi-user.target"];
      after = ["network.target"];
      environment = {
        PYTHONPATH = "${src}";
        PYTHONDONTWRITEBYTECODE = "1";
        OMP_NUM_THREADS = "4";
      };
      serviceConfig = {
        ExecStart = "${python}/bin/python -m vskin.server --host 0.0.0.0 --port ${toString cfg.port}";
        Restart = "on-failure";
        DynamicUser = true; # throwaway system user, no home, no state
        MemoryMax = "3G"; # each open photo holds ~60 MB of edge maps
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };

    networking.firewall.allowedTCPPorts = lib.mkIf cfg.openFirewall [cfg.port];
  };
}
