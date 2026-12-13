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

  networking.hostName = "ethanServer";
  networking.networkmanager.enable = true;
  security.sudo = {
    enable = true;
    wheelNeedsPassword = false;
  };

  # Switch bootloader to grub (non-uefi system)
  systemdBoot.enable = false;
  boot.loader = {
    systemd-boot.enable = false;
    grub.enable = true;
    grub.device = "/dev/nvme0n1";
  };

  hardware.cpu.amd.updateMicrocode = true;

  # Optional Modules #####################################################

  hyprlandSystem.enable = false;
  ly.enable = false;
  mullvad.enable = false;
  pipewire.enable = false;
  pipewireCustom.enable = false;
  steam.enable = false;
  nerdFontsJetBrainsMono.enable = false;

  copyparty.enable = true;
  sshInto.enable = true;
  minecraftGTNHServer.enable = true;
  # minecraftVanillaServer.enable = true;
  emailScanner.enable = true;
  syncthing.enable = true;
  updateAsinReference.enable = true;
  audiobookshelf.enable = true;
  jellyfin.enable = true;
  headscale.enable = true;
  caddy.enable = true;
  tailscale.enable = true;
  vaultwarden.enable = true;

  home-manager.users.ethan = {
    cifs-utils.enable = false;
    grimblast.enable = false;
    hyprland.enable = false;
    pwvucontrol.enable = false;
    qpwgraph.enable = false;
    swaync.enable = false;
    waybar.enable = false;
    wofi.enable = false;
    stylix.targets={
      gnome.enable = false;
      gnome-text-editor.enable = false;
      eog.enable = false;
      gtk.enable = false;
    };

    kitty.enable = true;
    starship.enable = true;
    yazi.enable = true;
    wl-clipboard.enable = true;
  };
}
