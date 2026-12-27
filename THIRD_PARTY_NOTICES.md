# Third-Party Notices

`py-coverlet` is a clean-room, zero-dependency Python 3.12+ implementation designed for
format and behavioral parity with Coverlet. It bundles no third-party code or runtime
dependencies.

## Reference Specifications & Upstream Compatibility

- **Coverlet** (https://github.com/coverlet-coverage/coverlet)
  - License: MIT License
  - Used as the behavioral reference and differential parity oracle for Cobertura XML,
    OpenCover XML, Coverlet native JSON, LCOV, `.runsettings` (`XPlat Code Coverage`)
    filter semantics, and threshold evaluation.

- **Cobertura XML Schema** (https://cobertura.github.io/cobertura/)
  - Used for Cobertura XML ingestion and serialization compatibility.

- **OpenCover XML Format** (https://github.com/OpenCover/opencover)
  - License: MIT License
  - Used for OpenCover XML sequence-point and branch-point ingestion compatibility.
