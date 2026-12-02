# Evaluate the real Home Manager option without activating a configuration.
{ homeManager, pkgs ? import <nixpkgs> { } }:

let
  home = import (homeManager + "/modules") {
    inherit pkgs;
    configuration = {
      home.username = "fixture";
      home.homeDirectory = "/home/fixture";
      home.stateVersion = "25.11";
      programs.kakoune = {
        enable = true;
        plugins = [ (pkgs.callPackage ../. { }) ];
      };
    };
  };
in
home.config.programs.kakoune.finalPackage
