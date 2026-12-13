{
  config,
  lib,
  ...
}: {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    vaultwarden.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.vaultwarden.enable {
    # Actual content of the module goes here:

    services.vaultwarden= {
      enable = true;
      dbBackend = "sqlite";
      backupDir = "/var/backup/vaultwarden";
      config = {
        ROCKET_ADDRESS = "127.0.0.1";
        ROCKET_PORT = 8222;
        DOMAIN = "https://vault.gabe.soy";
        SIGNUPS_ALLOWED = false;  
      };
      
    };
   
    
  };
}
