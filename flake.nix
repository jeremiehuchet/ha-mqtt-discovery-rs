{
  description = "Rust types for Home Assistant MQTT discovery, generated from Home Assistant itself";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      tools =
        pkgs:
        let
          python = pkgs.python314;

          # Binary wheels pulled by the MQTT platforms (numpy, av, PyTurboJPEG...)
          # look for these libraries at runtime.
          wheelLibraries = pkgs.lib.makeLibraryPath [
            pkgs.zlib
            pkgs.stdenv.cc.cc.lib
            pkgs.libjpeg_turbo
          ];

          # Shared prelude: run from the repository root.
          prelude = ''
            root="$(git rev-parse --show-toplevel)"
            cd "$root"
          '';
        in
        rec {
          # Install the Home Assistant version of generator/HA_VERSION in a virtual
          # environment of .cache/, and print its Python interpreter.
          ha-venv = pkgs.writeShellApplication {
            name = "ha-venv";
            runtimeInputs = [
              pkgs.git
              pkgs.uv
              pkgs.stdenv.cc
            ];
            text = ''
              ${prelude}
              version="$(cat generator/HA_VERSION)"
              venv="$root/.cache/ha-venv/$version"
              export UV_PYTHON_DOWNLOADS=never
              if [ ! -e "$venv/.complete" ]; then
                echo "Installing Home Assistant $version in $venv" >&2
                rm -rf "$venv"
                uv venv --quiet --python ${python}/bin/python3 "$venv" >&2
                VIRTUAL_ENV="$venv" uv pip install --quiet "homeassistant==$version" jsonschema rfc3987 >&2
                LD_LIBRARY_PATH="${wheelLibraries}" "$venv/bin/python" -I generator/requirements_for_mqtt.py > "$venv/requirements.txt"
                VIRTUAL_ENV="$venv" uv pip install --quiet -r "$venv/requirements.txt" >&2
                touch "$venv/.complete"
              fi
              echo "$venv/bin/python"
            '';
          };

          # Export the JSON Schemas from Home Assistant into schemas/ and check them.
          ha-export-schemas = pkgs.writeShellApplication {
            name = "ha-export-schemas";
            runtimeInputs = [
              pkgs.git
              ha-venv
            ];
            text = ''
              ${prelude}
              python="$(ha-venv)"
              export LD_LIBRARY_PATH="${wheelLibraries}"
              rm -rf schemas
              "$python" -I generator/export_schemas.py --out schemas
              "$python" -I generator/check_schemas.py schemas
            '';
          };

          # Check the discovery examples of the Home Assistant documentation against
          # the schemas: ha-check-docs <home-assistant.io checkout>
          ha-check-docs = pkgs.writeShellApplication {
            name = "ha-check-docs";
            runtimeInputs = [
              pkgs.git
              ha-venv
            ];
            text = ''
              docs="$(realpath "''${1:?usage: ha-check-docs <home-assistant.io checkout>}")"
              ${prelude}
              "$(ha-venv)" -I generator/check_schemas.py schemas "$docs/source/_integrations"
            '';
          };

          # Generate the Rust types of src/generated/ from schemas/.
          ha-codegen = pkgs.writeShellApplication {
            name = "ha-codegen";
            runtimeInputs = [
              pkgs.git
              python
              pkgs.rustfmt
            ];
            text = ''
              ${prelude}
              python3 -I generator/codegen_rust.py --schemas schemas --out src/generated
              rustfmt --edition 2024 src/generated/*.rs
            '';
          };

          # Move to a Home Assistant version (the latest release by default),
          # regenerate everything and run the tests: ha-update [version]
          ha-update = pkgs.writeShellApplication {
            name = "ha-update";
            runtimeInputs = [
              pkgs.git
              pkgs.curl
              pkgs.jq
              ha-export-schemas
              ha-codegen
            ];
            text = ''
              ${prelude}
              version="''${1:-$(curl -fsSL https://pypi.org/pypi/homeassistant/json | jq -r .info.version)}"
              echo "$version" > generator/HA_VERSION
              ha-export-schemas
              ha-codegen
              if command -v cargo > /dev/null; then
                cargo test --quiet
              fi
              echo "Generated from Home Assistant $version"
            '';
          };
        };
    in
    {
      packages = forAllSystems (pkgs: tools pkgs // { default = (tools pkgs).ha-update; });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages =
            [
              pkgs.cargo
              pkgs.rustc
              pkgs.rustfmt
              pkgs.clippy
              pkgs.rust-analyzer
              pkgs.python314
              pkgs.uv
            ]
            ++ builtins.attrValues (
              removeAttrs (tools pkgs) [ "ha-venv" ]
            );
          RUST_SRC_PATH = "${pkgs.rustPlatform.rustLibSrc}";
        };
      });

      formatter = forAllSystems (pkgs: pkgs.nixfmt-rfc-style);
    };
}
