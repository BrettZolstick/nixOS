{
  lib,
  ...
}: {
  imports =
    [
      # Imports hardware-configuration.nix from the default location
      # this allows for the configuration to be built straight from github on any NixOS with flakes enabled.
      /etc/nixos/hardware-configuration.nix # needs the --impure switch when running nixos-rebuild

      # include a list of all .nix files recursively under this directory					  v---------------------v
    ]
    ++ lib.filter (n: lib.strings.hasSuffix ".nix" n) (lib.filesystem.listFilesRecursive ../nixOSConfiguration/.);

  # Host specific options ################################################

  networking.hostName = "plexus";
  networking.networkmanager.enable = true;
  security.sudo = {
    enable = true;
    wheelNeedsPassword = false;
  };
  # services.udisks2.enable = true;

  # give 777 perms to mounted copyparty directory
  # filesystems."/mnt/copyparty".options = lib.mkafter [
  #   "uid=1001"
  #   "gid=100"
  #   "file-perms=0777"
  #   "dir-perms=0777"
  #   "umask=000"
  # ];

  # Optional Modules #####################################################

  openTabletDriver.enable = false;
  alsaScarlettGui.enable = false;
  plexusCifsShares.enable = true;

  pipewire.enable = true;
  virtManager.enable = true;
  printing.enable = true;
  gnomeDiskUtility.enable = true;
  KDEPartitionManager.enable = true;
  ventoy.enable = true;

  home-manager.users.ethanPlexus = {
    firefox.enable = true;
    office.enable = true;
    dolphin.enable = true;
    freerdp.enable = true;
    lutris.enable = true;
    easyEffects.enable = true;
    # chromium.enable = true;
    nwipe.enable = true;
    splashtopForRMM.enable = true;
    okular.enable = true;
    teams.enable = true;
    learnHarness.enable = true;
    taaaYukuRadar.enable = true;
    supercell-wx.enable = true;
    
  };
}
