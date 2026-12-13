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
        dns.magic_dns = true;
        dns.base_domain = "mesh.gabe.soy";
        dns.override_local_dns = false;
        policy = {
          mode = "file";
          path = ./policy.hujson;
        };
      };
      
    };
    
    
  };
}
