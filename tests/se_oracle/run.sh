#!/bin/sh
# Run Subtitle Edit's libse as an oracle, in Docker (nothing installed on the host).
#   SE_SOURCE=/path/to/subtitleedit tests/se_oracle/run.sh gen /out
#   SE_SOURCE=... tests/se_oracle/run.sh read /files/a.txt /files/b.xml
# Paths given are mounted at the same place inside the container.
set -e
here=$(cd "$(dirname "$0")" && pwd)
: "${SE_SOURCE:?set SE_SOURCE to a Subtitle Edit checkout}"
cache=${SE_ORACLE_CACHE:-$HOME/.cache/subtitld-se-oracle}
mkdir -p "$cache/nuget" "$cache/build"
mounts=""
for arg in "$@"; do
  case "$arg" in /*) d=$(dirname "$arg"); [ -d "$arg" ] && d="$arg"; mounts="$mounts -v $d:$d";; esac
done
exec docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -e DOTNET_CLI_TELEMETRY_OPTOUT=1 -e DOTNET_NOLOGO=1 \
  -v "$SE_SOURCE":/se:ro -v "$here":/oracle:ro -v "$cache/nuget":/tmp/.nuget -v "$cache/build":/build $mounts \
  mcr.microsoft.com/dotnet/sdk:10.0 sh -c '
    if [ ! -f /build/out/SeOracle.dll ] || [ /oracle/Program.cs -nt /build/out/SeOracle.dll ] || [ /oracle/SeOracle.csproj -nt /build/out/SeOracle.dll ]; then
      rm -rf /build/libse && cp -r /se/src/libse /build/libse && rm -rf /build/libse/bin /build/libse/obj &&
      mkdir -p /build/src && cp /oracle/SeOracle.csproj /oracle/Program.cs /build/src/ &&
      dotnet publish /build/src/SeOracle.csproj -c Release -o /build/out -p:BaseIntermediateOutputPath=/build/obj/ -v q >&2
    fi
    exec dotnet /build/out/SeOracle.dll "$@"' oracle "$@"
