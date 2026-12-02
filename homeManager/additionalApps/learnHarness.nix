{
  config,
  lib,
  pkgs,
  ...
}: let

version = "0.7.0";

learnHarness = pkgs.appimageTools.wrapType2 {
  pname = "learnharness";
  inherit version;

  src = pkgs.fetchurl {
    url = "https://github.com/amosblomqvist/learnharness/releases/download/v${version}/LearnHarness-${version}-x86_64.AppImage";
    sha256 = "772b5e04d380cbe8a72a75dbff269aeb6a47f4d4452711b1da8059a872067613";
  };
};

in {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    learnHarness.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.learnHarness.enable {

    home.packages = [learnHarness];

    xdg.desktopEntries.learnharness = {
      name = "LearnHarness";
      exec = "${learnHarness}/bin/learnharness";
      terminal = false;
      icon = "${pkgs.fetchurl {
        url = "https://learnharness.ai/assets/favicon-96.png";
        hash = "sha256-98Sz8wFlXQs+SIU01gzmWjsfX05devEyaStX+2hNTsE=";
      }}";

    };
    
  };
}
