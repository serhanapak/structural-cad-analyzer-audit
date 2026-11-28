# Optional ACadSharp DWG reader

The Python analysis path remains DXF-based. For a DWG input, callers must
explicitly select `dwg_okuyucu="acadsharp"` (Python API) or
`--dwg-okuyucu acadsharp` (CLI). Conversion runs in a fresh temporary folder;
the source DWG is opened read-only and is never used as an output path. The
resulting DXF is parsed by the same `ezdxf` analysis path as a normal DXF.

## Build

Build with the .NET 10 SDK:

```sh
dotnet publish pafta/dwg_sidecar/PaftaDwgReader.csproj -c Release -r osx-arm64 --self-contained true -p:PublishSingleFile=true -o pafta/dwg_sidecar/publish/osx-arm64
```

The bridge and ACadSharp build use the pinned vendored source and CSUtilities;
there are no additional NuGet runtime libraries. The .NET SDK/runtime is a
build-time dependency. Self-contained per-platform publish artifacts avoid a
separate .NET installation for end users.

For Windows and Linux, publish separately for `win-x64`, `linux-x64`, or the
target machine's RID. The single-file self-contained publish includes the
.NET runtime, so end users do not need a separate .NET installation. It is
larger than a framework-dependent build. A smaller framework-dependent
publish is also possible, but requires the matching .NET 10 runtime. Release
artifacts should be built and tested per supported platform; this source tree
does not claim that a single macOS binary is portable to other operating
systems.

The executable can be placed at the documented `publish/<rid>/` path or
selected with `PAFTA_ACADSHARP_READER`. When only a DLL is available, .NET 10
must be installed and `PAFTA_ACADSHARP_READER` must point to that DLL. No
automatic build, download, or runtime installation is attempted.

Reader warnings are preserved in the analysis report. Error-level notices,
unimplemented graphical entities, and unknown graphical entities stop the
conversion; the analyzer does not continue with a partial DXF as if conversion
had completed cleanly. Dimension-association/style metadata notices are
reported but do not by themselves discard otherwise readable geometry.

LibreDWG remains an independent, external conversion option. ODA File
Converter is not bundled and remains a separate validation tool.
