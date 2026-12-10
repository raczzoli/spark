# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

import sys

if len(sys.argv) > 1 and sys.argv[1] == "--bios-worker":
    from .bios_worker import main
    raise SystemExit(main(sys.argv[2:]))
else:
    from .gui import main
    raise SystemExit(main())
