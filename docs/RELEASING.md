# Building and publishing Spark

Set `VERSION` to the release version. Install `requirements-release.txt` and
`requirements-test.txt`, Pico SDK 2.3.1 with submodules, CMake, Ninja and an Arm
GNU toolchain (14.2 rel1 is used locally).

Run `python devtools/build_release.py --sdk C:/path/to/pico-sdk`.
Optional `--toolchain` and `--picotool` accept toolchain/configuration directories.
The builder runs the tests, compiles all ten board profiles, validates the UF2
board/family/build metadata and checks that the packaged GUI starts.
Startup checks use temporary settings and do not access USB devices or the network.
Use temporary settings for UI previews and tests. Exclude diagnostic snapshots
and test reports from the application package.

Output is updated directly in **release/app/** and **release/pico-firmwares/**.
The Windows application is **Spark.exe**, built from **Spark.spec**.
Edit `devtools/release_readme.txt` to change the instructions packaged as
`release/README.txt`. The builder inserts the version and build ID and
regenerates the checksums after packaging.
No candidate folders are created. Close the GUI before replacing its executable.
The build manifest records the source ID and dependencies. Record hardware
results and automated test results in release notes.

For application-only changes, run `python devtools/build_release.py --app-only`.
This updates the executable and manifests in place while preserving every
existing file in `release/pico-firmwares/`. The build manifest records the
application and firmware build IDs separately.

Before publishing:

1. Review the source diff and run the builder successfully.
2. Commit source, tests, docs, VERSION and the current release/app and
   release/pico-firmwares distribution with licenses and manifests; push the intended branch.
3. Create a `vMAJOR.MINOR.PATCH` version tag on that commit, matching `VERSION`.
4. Package only app/, pico-firmwares/, README.txt, build-info.json and the hash
   manifest. Do not include older ZIPs or release notes from earlier builds.
5. Name the archive `Spark-vMAJOR.MINOR.PATCH.zip`, for example `Spark-v0.8.1.zip`.
   Publish a normal GitHub Release and upload the package and checksum file.

The application checks the latest public stable release once per normal launch,
with a ten-second timeout. It offers only a strictly newer numeric version with
the matching uploaded ZIP asset. Drafts, prereleases, source-code archives and
releases without the package are ignored. Increase `VERSION` for every published
update; changing a build ID or replacing an asset under the same version does not
trigger a notice. Download opens the asset in the user's browser; extraction and
running the new executable remain manual. No updater executable, installer,
GitHub token or automatic firmware flashing is involved.

The repository includes the current ready-to-use release so Code > Download ZIP
contains both the EXE and UF2 files. Older ZIP archives, local SDKs, research
downloads and hardware-specific repair data remain excluded. Never distribute customer dumps, laptop BIOS/EC
images, driver installers or proprietary programming software with this project.
