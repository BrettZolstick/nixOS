{
  config,
  lib,
  pkgs,
  ...
}: let

  typeBeat = pkgs.appimageTools.wrapType2 {
    pname = "typebeat";
    version = "unstable";

    src = pkgs.fetchurl {
      url = "https://dl.typebeat.sh/downloads/typebeat-linux.AppImage";
      sha256 = "GWgFtZckgaJfRBqIQlmpYaW4Nc65OzFT9N61WwrXJAQ=";
    };

    extraPkgs = pkgs: [pkgs.icu];
  };

in {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    typeBeat.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.typeBeat.enable {

    home.packages = [typeBeat];

    xdg.desktopEntries.typebeat = {
      name = "type!beat";
      exec = "${typeBeat}/bin/typebeat";
      terminal = false;
      icon = "${pkgs.fetchurl {
        url = "https://typebeat.sh/favicon.svg";
        hash = "sha256-0Yt55l9VMQZ2ieW39Cb7RZjjWI6NxQre58N1xT0+6p0=";
      }}";
    };
    
  };
}
