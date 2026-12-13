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
      package = pkgs.caddy.withPlugins {
        plugins = ["github.com/caddy-dns/cloudflare@v0.2.4"];
        hash = "sha256-rpvV/CHi6aqTqJbMtoSDuOUIENkhOdXwbOiXtOkJEmw=";
      };
      environmentFile = "/etc/secrets/cloudflare/caddy.env";

      virtualHosts = {
        "headscale.gabe.soy".extraConfig = ''
          reverse_proxy 127.0.0.1:8080    
        '';

        "vault.gabe.soy".extraConfig = ''
          # Obtain a trusted HTTPS certificate using DNS-01.
          tls {
            dns cloudflare {env.CLOUDFLARE_API_TOKEN}
          }

          # Match connections originating from the mesh IPv4 range.
          @mesh {
            remote_ip 100.64.0.0/10
            not remote_ip 100.115.922.0/23 //exclude the reserved ChromeOS subnet
          }

          # Forward mesh connections to Vaultwarden.
          handle @mesh {
            reverse_proxy 127.0.0.1:8222
          }

          # Reject all other connections.
          handle {
            respond "Forbidden" 403
          }    
        '';
      };
    };

    networking.firewall.allowedTCPPorts = [ 80 443 ];
    
  };
}
