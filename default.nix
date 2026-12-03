{
  lib,
  stdenvNoCC,
  rustPlatform,
  makeWrapper,
  kakoune-unwrapped,
  python3,
  ripgrep,
  gitMinimal,
}:
let
  matcher = rustPlatform.buildRustPackage {
    pname = "nucleo-helper-util";
    version = "0.1.0";
    src = lib.fileset.toSource {
      root = ./matcher;
      fileset = lib.fileset.unions [
        ./matcher/Cargo.toml
        ./matcher/Cargo.lock
        ./matcher/src
      ];
    };
    cargoLock.lockFile = ./matcher/Cargo.lock;
  };
  python = python3.withPackages (ps: [ ps.wcwidth ]);
in
stdenvNoCC.mkDerivation {
  pname = "kakoune-fuzzy-picker";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./rc
      ./libexec
      ./Makefile
      ./LICENSE
      ./THIRD-PARTY.md
      ./licenses
      ./README.md
    ];
  };
  nativeBuildInputs = [ makeWrapper ];
  dontBuild = true;
  installPhase = ''
    runHook preInstall
    make install PREFIX="$out" MATCHER="${matcher}/bin/nucleo-helper-util"
    wrapProgram "$out/share/kak/autoload/plugins/kakoune-fuzzy-picker/libexec/picker" \
      --prefix PATH : ${
        lib.makeBinPath [
          python
          kakoune-unwrapped
          ripgrep
          gitMinimal
        ]
      }
    runHook postInstall
  '';
  meta = {
    description = "Fuzzy file and buffer pickers using native Kakoune selections";
    license = with lib.licenses; [
      mit
      mpl20
    ];
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
  };
}
