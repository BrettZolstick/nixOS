{
  config,
  pkgs,
  lib,
  ...
}: let
  taaaYukuRadar = pkgs.stdenv.mkDerivation rec {
    pname = "taaa-yuku-radar";
    version = "0.3.4";

    src = pkgs.fetchurl {
      url = "https://github.com/RiotTheClanker/radar-app/releases/download/v${version}/radar-app_${version}_amd64.deb";
      sha256 = "b06abcad4491525cd30418955993963cda2455935ffa3a4f5426b10d067f0159";
    };

    nativeBuildInputs = with pkgs; [
      dpkg
      autoPatchelfHook
      makeWrapper
    ];

    buildInputs = with pkgs; [
      gtk3
      glib
      glibc
      stdenv.cc.cc.lib
      libepoxy
      libGL
      libsecret
      libnotify
      openssl
      curl
      zlib
      jdk21
    ];

    unpackPhase = ''
      runHook preUnpack
      dpkg-deb --extract "$src" .
      runHook postUnpack
    '';

    dontBuild = true;

    installPhase = ''
      runHook preInstall

      # Copy the Debian package contents into the Nix store.
      mkdir -p "$out"
      cp -a usr/. "$out/"

      # Preserve any additional bundled application files.
      if [ -d opt ]; then
        cp -a opt "$out/"
      fi

      # Create the executable launcher directory.
      mkdir -p "$out/bin"

      # Expose the bundled Rust libraries to the existing executable.
      wrapProgram "$out/bin/radar-app" \
        --prefix LD_LIBRARY_PATH : "$out/lib/radar-app/lib"

      runHook postInstall
    '';

    preFixup = ''
      addAutoPatchelfSearchPath "${pkgs.jdk21}/lib/openjdk/lib/server"
    '';

    meta = {
      description = "Professional-grade NEXRAD weather radar";
      homepage = "https://riot-the-clanker.com/radar/";
      license = lib.licenses.mit;
      platforms = ["x86_64-linux"];
    };
  };
in {
  # Allow the application to be toggled per host.
  options.taaaYukuRadar.enable = lib.mkOption {default = false;};

  # Install the application only when enabled.
  config = lib.mkIf config.taaaYukuRadar.enable {
    home.packages = [taaaYukuRadar];

    xdg.desktopEntries.taaa-yuku-radar = {
      name = "Taa'a Yuku Radar";
      genericName = "Weather Radar";
      comment = "NEXRAD severe weather radar";
      exec = "${taaaYukuRadar}/bin/radar-app";
      terminal = false;
      categories = ["Science" "Education"];
    };
  };
  
}
