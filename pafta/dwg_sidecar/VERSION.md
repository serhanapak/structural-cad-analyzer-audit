# ACadSharp sidecar provenance

- Upstream: [DomCR/ACadSharp](https://github.com/DomCR/ACadSharp)
- Exact upstream source commit: `d7fd6b0`
- Upstream project metadata at that commit: `3.8.37` (the verified fix is a source commit; it is not relabeled as an upstream 3.8.38 package)
- License: MIT; see `vendor/ACadSharp/LICENSE`
- Transitive source dependency: CSUtilities, commit `a6505ab24bb45eac91e912179b2049136b7e88af`, MIT; see `vendor/CSUtilities/LICENSE`
- Build target: .NET 10.0; no Python dependency is added.
- The vendored project file is narrowed to `net10.0` for this bridge build; its
  source code is pinned to the commit above. This avoids restoring unused
  `net48`/`netstandard` package dependencies.

The `vendor` tree contains only the source files needed by ACadSharp's project
and its two shared CSUtilities source projects. Build outputs are excluded.
The reader is opt-in and never changes a DWG in place.
