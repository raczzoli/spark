# Code map and regression checks

The supported ITE flash algorithms are selected from numeric EC revision and
flash-command signatures in `app/flash_protocols.py`. There is no whitelist of
laptop boards or individual ITE part numbers. Capacity remains a user selection.
IT51xx/IT55xx use the v2 path with legacy or extended numeric identity handling;
IT8xxx retains revision-based selection. Host and firmware ranges extend to
1 MiB. See [ITE.md](ITE.md) for session commands and flash geometry.

## Host

- `app/gui.py`, `app/gui_layout.py`: the EC tool's widgets, progress, save/open
  dialogs and UI state. EC keepalive policy remains with this tool.
- `app/window_chrome.py`: themed Spark title bar and native Windows frame handling.
  Caption dragging, edge resizing, maximize/restore and Snap hit testing stay with
  the OS; maximized client bounds respect the monitor work area. Close always
  delegates to the existing operation and unsaved-backup guards in `Window.closeEvent`.
- `app/controller.py`: shared operation ownership. One worker runs at a time;
  the controller waits for native thread exit before releasing the Python worker
  wrapper or reporting idle. The `finished` signal alone precedes deferred object
  deletion and thread-local cleanup. USB inventory shutdown uses the same rule.
  It has no EC commands, target models or widget dependencies.
- `app/operations.py`: a worker owns an entire connect/read/erase/write operation,
  including USB cleanup. It emits one terminal result. Cleanup warnings do not
  replace a successful verification or hide an earlier programming error.
- `app/session.py`: EC connection, existing-session reuse, power-cycle recovery,
  identity checks and background keepalive. No Qt widgets.
- `app/transport.py`: USB CDC framing, capability negotiation, response validation
  and command timeouts. New firmware supports request IDs; replies from an older
  request are ignored. After a timeout, this connection sends no more commands.
  Closing the shared transport only closes USB; it sends no target commands.
- `app/ec_transport.py`: EC command adapter, EC-specific timeout budgets,
  power-cycle entry, ITE register/flash commands and legacy raw I2C commands.
  Its cleanup sends the existing `RELEASE` command before closing USB, unless
  a timeout has made the connection unsynchronized. ENE command encoding remains
  in `app/ene.py`, using the same EC adapter and cleanup.
- `app/ec.py` selects ITE programming commands. Both the pre-erase status
  message and the writer use `fast_block_size` to prefer 256-byte transfers
  over 64-byte transfers when supported. Register-level fallback sequences
  stay separate because their first word and status polling differ.
- `app/geometry.py` defines the ITE capacities and page geometry used for
  programming. BIOS detection can recognize smaller components too.
- `app/page_flash.py` handles 256-byte reads, writes and verification for MEC
  and NPCX. Drivers supply the command prefix, address width, sector size,
  identity, range checks and write protection rules. MEC1503 overrides page
  reads and erase to respect the detected image boundaries.
- `app/npcx.py`, `app/npcx_models.py`: NPCX SWD profiles, detected flash capacity,
  protection gates and full-image operations. `firmware/swd.c` implements SW-DP/
  AHB-AP; `firmware/npcx.c` performs FIU transactions without loading target RAM.
  `npcx_commands.c` shares the existing tagged serial interface. NPCX owns GPIOs
  exclusively until RELEASE/ENDSESSION, error cleanup or idle expiry. See [NPCX](NPCX.md).
- `app/mec.py`, `app/mec_models.py`: MEC1527/MEC1727 application profiles with
  fixed 512 KiB integrated flash and host verification. `app/mec1503.py` and
  `app/mec_image.py` detect one or two Microchip PHCM v1 images with variable
  locations and sizes, without OEM/board identifiers. File parsing precedes USB
  access; target geometry is checked before mutation. Backups include only declared
  EC contents, with FF padding. Boundary sectors preserve surrounding data;
  Erase retains boot headers for reconnection. Other numeric profiles
  remain only as research/firmware regression inputs. `firmware/mec.c` uses the same
  ARM transport with QMSPI, separate MEC170x register bases, protection/SAF gates
  and independently enforced region bounds. MEC1503 also uses the configured SAF
  portal and a saved/restored 64-byte SRAM buffer, without executing a RAM loader.
  `mec_commands.c` joins the existing
  router. Both SWD backends close only their own session, before shared GPIO
  release. See [MEC](MEC.md).
- `app/ene.py`: common ENE EDI flash engine; compatibility groups
  and selected ranges are in `app/ene_families.py`. Physical models, pinouts and
  identity restrictions are in `app/ene_models.py`. See [ENE](ENE.md).
- `app/pd.py`: TI 4CC host-interface discovery, identity, external SPI read,
  erase, programming and full readback verification. It selects native Pico
  mailbox commands or the generic I2C transport without a silicon-ID allowlist.
- `app/pd_operations.py` checks the input file before opening USB. The worker
  rechecks identity and the CCG range before changing flash. It finishes the
  device protocol and closes the transport before reporting success.
- `app/pd_i2c.py`: plain 8/16-bit register transport, without TI length framing.
- `app/pd_ccg.py`: CCG HPI firmware-region read/erase/write, controller-reported
  bootloader boundary, bootloader entry and bounded device-event polling.
  Metadata is invalidated before erase and committed after programming;
  controller-managed sequence changes must match the documented increment.
- `app/pd_ccg_image.py`: CY/IF metadata, bounds, overlapping-firmware detection,
  checksum/CRC32 validation and region/full-file normalization.
- `app/pd_st.py`: STUSB4500/4700/4710 five-sector customer NVM read, erase, program,
  verification and relocking. Both backends use existing Pico I2C commands.
- `app/pd_gui.py`, `app/pd_models.py`: PD workspace and model storage profiles.
  Model selection starts empty. External SPI capacity is selected manually;
  internal-capacity profiles provide a fixed, disabled Size field.

The worker negotiates required capabilities before erase. Write remains
erase → program → full verification, without an automatic backup or erased-flash
scan. Keepalive and disconnect run on the worker thread. Failed operations clear
the GUI's connected state; a completed read remains available even if cleanup fails.
Spark checks the ITE debug hold every 15 seconds while the EC workspace is
active and USB is idle. The firmware expires the hold after 30 seconds without
renewal. The keepalive and USB identification workers retain exclusive access
to USB while navigation and configuration remain available. A click during a
keepalive queues one operation after any required file selection and confirmation.
The controller starts it after the keepalive thread exits. Losing the session,
unplugging Pico or closing the window cancels a queued operation.

Spark opens with EC Programmer, PD Controller and BIOS Utils. The shared
`InterfaceBar` sits above the tabs in `WorkspaceTabs`. EC and PD share USB
discovery and the operation controller. BIOS Utils processes local files
in a separate worker process without accessing Pico.

`app/interface.py` enumerates USB devices every 800 ms on a separate thread.
It filters the Pico SDK CDC VID/PIDs for RP2040 and RP2350. Identification
uses HELLO/CAPS/INFO and waits until the controller is idle. Ordinary UART,
Bluetooth, BOOTSEL and MicroPython devices are excluded. Firmware INFO supplies
the board model. A legacy device without INFO is labelled accordingly. Failed
or busy ports retry with backoff.

Spark keeps a confirmed device while it remains present. On reconnect it
prefers the previous USB serial, then the previous port and finally the first
compatible port. Generation checks prevent stale results from restoring a lost
session. Completed EC and PD backups remain available after disconnection.
Shutdown waits for inventory and operation threads to finish.

Foreground device operations and unsaved reads block workspace changes.
Leaving EC stops the keepalive timer and ends the session before a PD operation
can use USB. Each operation opens and closes its own USB connection.

USB startup retries HELLO up to three times on the same serial handle, within
the original timeout. Partial greeting fragments are accumulated; stale replies
are ignored until a complete known greeting arrives. CAPS ignores duplicate
HELLO replies before negotiating tagged framing. Handshake recovery sends no
target commands or leading newline that could complete a
previously interrupted target command. Failure identifies the port and reports
startup/busy/incompatible firmware as possibilities rather than asserting that
a previous command is still running.

## BIOS analysis and export

1. `app/bios_parser.py` adapts parser objects into a tree. `Span` in
   `app/bios.py` describes a range in the file cache. Only spans with a
   `source_offset` can be traced directly to the original input bytes.
2. `app/bios_regions.py` contains format detectors. For a new format, check
   its bounds and return the evidence with each candidate. The parser and
   the export list both read Intel ranges through `intel_region_table`.
3. `RegionScan` in `app/bios_scan.py` walks nested packages, selects
   candidates and publishes the visible regions. Controller images and
   container records have separate paths because records can contain
   further images. Preserve the parent bounds when decoding a package.
4. `app/bios_programming.py` checks whether a component is a complete image
   for programming. Export revalidates the bytes and any required enclosing
   record. Keep the original component available even if this check fails.

Use generated examples from `tests/bios_fixtures.py` and
`tests/bios_container_fixtures.py` in tests and packaged-worker checks.
For local samples, `devtools/bios_corpus.py` can compare two runs with
`--compare-tag` and verify exports with `--verify-exports --verify-programming`.

## Firmware

- `main.c`, `line_reader.h`: USB input loop; discard an oversized command through
  its newline so its trailing text cannot become a second command.
- `usb_commands.c`, `usb_output.c`: USB framing, tagged replies, common metadata
  and routing to the installed tool's command handler. `command_parse.h` holds
  the shared bounded hex parser.
- `ec_commands.c`: EC routing, capability response, timeout budgets and ITE/ENE
  coexistence rules. `ite_commands.c` and `ene_commands.c` parse their respective
  command sets. Existing command strings, replies and ordering are preserved.
- `pd_commands.c`: `PD4CC1` mailbox operations. `PDTASK` executes a complete
  4CC task with bounded register lengths, idle/completion polling and I2C errors;
  `PDREAD` groups 16-byte `FLrd` tasks into reads of up to 256 bytes. Erase and
  programming commands are never replayed after an unknown USB outcome.
- `device_runtime.c` runs the active session timer. Both cleanup paths attempt
  to close every JTAG and SWD engine, including after an earlier close failed.
- `mec.c` checks identity and ownership, halts the target and opens either
  the SAF portal or QMSPI. Entry failures share the same restoration path.
- `i2c_bus.c`: protocol-independent open-drain GPIO/I²C, bounded clock stretching
  and transaction deadlines. It has no ITE register state.
- `ite_bus.c`: ITE write adapter and selected-register tracking, including cursor
  invalidation when the legacy EC pin mapping changes. Both atomic EC commands
  and legacy split `WRITE` commands use this adapter.
- `ite_dbgr.c`: waveform, GPIO mapping, reset-time entry and register access.
- `ite_session.c`: watchdog hold, expiry and register-cursor restoration.
- `ite_flash.c`: page reads, sector erase, legacy AAI, newer AAI and page program.
- `ene_edi.c`: common EDI transport/page engine, with hardware revision
  parameters for capacity bounds and entry/watchdog behavior.

The PIO tail wait includes all 16 states that can remain after its FIFO empties.
Waveform contents, rates and SDA/SCL mapping are preserved. I²C retains the
validated 5 µs delays. `I2CTIMING 3` and `I2CTIMING 2` are developer-only experiments;
the GUI explicitly selects 5. Faster timing is not enabled or claimed tested.

Atomic `REGREAD`, `REGWRITE`, `FLASHID`, `SPISTATUS` and `ERASESECTOR` reduce USB
round trips and prevent idle watchdog work from interrupting these sequences.
The watchdog also restores the selected register for legacy split commands.
`RELEASE` frees the bus while keeping the timed debug hold; `ENDSESSION` stops
feeding it when the GUI closes. It does not itself reset or boot the target EC.

## Verification limits

MEC1663 uses a separate ARC/JTAG engine (`arc.c`, `jtag_io.c`, `mec1663.c`)
alongside the existing ARM SWD engines. JTAG scans are clocked by PIO/DMA and
the USB router gives the engine exclusive ownership until cleanup. The host
shares the MEC block-transfer loops with a distinct command prefix and 2 KiB
erase geometry; the existing SWD defaults are unchanged. The GUI selects a
fixed 256 KiB profile and exposes four JTAG GPIOs plus optional nTRST.

`python -m unittest discover -s tests -v` runs host tests and compiles actual C
flash/session/parser code against a recording bus. `tests/native_build.py` selects
the compiler and flags. Each suite names its harness and production C files.
Install `requirements-test.txt` on Windows or provide a native C compiler.
No test opens a real serial port.

`tests/fixtures/ite_flash_traces.json` records 18 command traces produced by the
pre-refactor C functions: legacy AAI 64/256, newer AAI 64/256, page program 64 and
page read, with success and injected write failures. The fixture records the
original source SHA-256. The harness fixes time/status responses; this protects
transaction ordering, not electrical timing or actual flash behavior. Separate
tests exercise watchdog cursor restoration, parser rejection, overflow recovery,
tagged output and atomic sector erase. Native tests also exercise the production
ITE cursor adapter, separation from generic bus writes, EC lifecycle cleanup and
ENE command exclusion. Host tests cover shared USB cleanup and exclusive worker
ownership through thread completion on both success and failure.

PD tests execute the production C mailbox handler against a scripted I2C target
and cover discovery, transport framing, flash contents, write verification and
errors. GUI checks use temporary settings for model selection, manual external
capacity, fixed internal-capacity presentation, unsaved backups, USB loss and
shared-worker exclusion. Read-only flash blocks can retry reported bus faults;
erase/program operations and commands with unknown USB outcomes are not replayed.

The release builder supports ten board profiles and checks UF2 metadata. A successful
compile or simulation is not hardware validation. Build output is updated in release/;
the manifest does not imply that it has been exercised on a physical ITE target.
