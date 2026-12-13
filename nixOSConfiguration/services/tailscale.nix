{
  config,
  lib,
  ...
}: {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    tailscale.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.tailscale.enable {
    # Actual content of the module goes here:

    services.tailscale.enable = true;
   
    
  };
}
