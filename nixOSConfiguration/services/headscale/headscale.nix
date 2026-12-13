{
  config,
  lib,
  ...
}: {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    headscale.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.headscale.enable {
    # Actual content of the module goes here:

    services.headscale = {
      enable = true;
      settings = {
        server_url = "https://headscale.gabe.soy";
        listen_addr = "127.0.0.1:8080";
        metrics_listen_addr = "127.0.0.1:9090";
        database.type = "sqlite";
        policy = {
          mode = "file";
          path = ./policy.hujson;
        };
        dns = {
          magic_dns = true;
          base_domain = "mesh.gabe.soy";
          override_local_dns = false;
          extra_records = [
            {
              name = "vault.gabe.soy";
              type = "A";
              value = "100.64.0.1";
            }
          ];
        };
      };
      
    };
    
    
  };
}
