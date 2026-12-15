{
  config,
  pkgs,
  lib,
  ...
}: {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    supercell-wx.enable = lib.mkOption {
      default = true;
    };
  };

  config = lib.mkIf config.supercell-wx.enable {
    # Actual content of the module goes here:

    home.packages = with pkgs; [
      supercell-wx
    ];
  };
}
