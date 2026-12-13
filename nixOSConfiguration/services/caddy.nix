{
  config,
  lib,
  pkgs,
  ...
}: {
  # This is wrapped in an option so that it can be easily toggled elsewhere.
  options = {
    caddy.enable = lib.mkOption {
      default = false;
    };
  };

  config = lib.mkIf config.caddy.enable {
    # Actual content of the module goes here:

    services.caddy = {
      enable = true;
      virtualHosts."headscale.gabe.soy".extraConfig = ''
        reverse_proxy 127.0.0.1:8080    
      '';
      package = pkgs.caddy.withPlugins {
        plugins = ["github.com/caddy-dns/cloudflare@v0.2.4"];
        hash = "sha256-rpvV/CHi6aqTqJbMtoSDuOUIENkhOdXwbOiXtOkJEmw=";
      };
      environmentFile = "/etc/secrets/cloudflare/caddy.env";
    };

    networking.firewall.allowedTCPPorts = [ 80 443 ];
    
  };
}
