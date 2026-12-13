{
  pkgs,
  ...
}: {
  # Initial install version
  system.stateVersion = "25.05";

  # Use latest kernel
  boot.kernelPackages = pkgs.linuxPackages_latest;

  # Internationalization
  i18n.defaultLocale = "en_US.UTF-8";
  i18n.extraLocaleSettings = {
    LC_ADDRESS = "en_US.UTF-8";
    LC_IDENTIFICATION = "en_US.UTF-8";
    LC_MEASUREMENT = "en_US.UTF-8";
    LC_MONETARY = "en_US.UTF-8";
    LC_NAME = "en_US.UTF-8";
    LC_NUMERIC = "en_US.UTF-8";
    LC_PAPER = "en_US.UTF-8";
    LC_TELEPHONE = "en_US.UTF-8";
    LC_TIME = "en_US.UTF-8";
  };

  # X11 Keymap
  services.xserver.xkb = {
    layout = "us";
    variant = "";
  };

  # Allow unfree packages
  nixpkgs.config.allowUnfree = true;

  # Experimental Features
  nix.settings.experimental-features = ["flakes" "nix-command"];

  # Enable stylix
  stylix = {
    enable = true;
    targets = {
      gtk.enable = false;
      qt.enable = false;
    };
    enableReleaseChecks = false;
  };

  # Enable wooting
  hardware.wooting.enable = true;

  # Automatic Timezone
  services.automatic-timezoned.enable = true;

  nix.extraOptions = ''
    extra-substituters = https://devenv.cachix.org https://devenv.cachix.org
    extra-trusted-public-keys = devenv.cachix.org-1:w1cLUi8dv3hnoSPGAuibQv+f9TZLr6cv/Hm9XgU50cw=
  ''; 
}
