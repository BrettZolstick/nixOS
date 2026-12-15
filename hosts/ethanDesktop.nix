{lib, ...}: {
  imports =
    [
      # Imports hardware-configuration.nix from the default location
      # this allows for the configuration to be built straight from github on any NixOS with flakes enabled.
      /etc/nixos/hardware-configuration.nix # needs the --impure switch when running nixos-rebuild

      # include a list of all .nix files recursively under this directory					  v---------------------v
    ]
    ++ lib.filter (n: lib.strings.hasSuffix ".nix" n) (lib.filesystem.listFilesRecursive ../nixOSConfiguration/.);

  # Host specific options ################################################

  networking.hostName = "ethanDesktop";
  networking.networkmanager.enable = true;
  security.sudo = {
    enable = true;
    wheelNeedsPassword = false;
  };

  # Udev rules
  services.udev.extraRules = ''
    # Prevent Hyprland's tablet settings from interfering with Open Tablet Driver
    ATTRS{name}=="Wacom One by Wacom M Pen", ENV{LIBINPUT_IGNORE_DEVICE}="1"

    # Generic Wooting devices
    SUBSYSTEM=="hidraw", ATTRS{idVendor}=="31e3", TAG+="uaccess"
    SUBSYSTEM=="usb", ATTRS{idVendor}=="31e3", TAG+="uaccess"
  '';

  # Optional Modules #####################################################

  AMDGraphics.enable = true;
  openTabletDriver.enable = true;
  alsaScarlettGui.enable = true;
  rcloneShares.enable = true;
  sshInto.enable = true;
  syncthing.enable = true;
  bluetooth.enable = true;
  webDrivers.enable = true;
  pipewire.enable = true;
  tailscale.enable = true;

  home-manager.users.ethan = {
    aniCli.enable = true;
    blender.enable = true;
    # calibre.enable = true;
    firefox.enable = true;
    # freecad.enable = true;
    # freerdp.enable = true;
    kicad.enable = true;
    lingot.enable = true;
    orcaSlicer.enable = true;
    osuLazer.enable = true;
    osuStable.enable = true;
    osuNeomod.enable = true;
    sigil.enable = true;
    todoist.enable = true;
    vesktop.enable = true;
    discord.enable = true;
    wootility.enable = true;
    prismLauncher.enable = true;
    gamescope.enable = true;
    # missionCenter.enable = true;
    audacity.enable = true;
    renoise.enable = true;
    furnace.enable = true;
    musescore.enable = true;
    obsStudio.enable = true;
    krita.enable = true;
    # figma.enable = true;
    # woeusb.enable = true;
    mcrcon.enable = true;
    office.enable = true;
    deadlockModManager.enable = true;
    # hytaleLauncher.enable = true;
    java25.enable = true;
    bluebubbles.enable = true;
    mangojuice.enable = true;
    # xmage.enable = true;
    easyEffects.enable = true;
    # chromium.enable = true;
    # qemu.enable = true;
    python.enable = true;
    # kdenlive.enable = true;
    nodeJs.enable = true;
    ardour.enable = true;
    qdirstat.enable = true;
    dolphin.enable = true;
    arduino.enable = true;
    vlc.enable = true;
    ytdlp.enable = true;
    learnHarness.enable = true;
    typeBeat.enable = true;
    taaaYukuRadar.enable = true;
    
    mangohud.enable = false;
  };
}
