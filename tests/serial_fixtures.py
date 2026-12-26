# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

class FakePort:
    def __init__(self, *args, **kwargs):
        self.is_open = True
        self.timeout = kwargs.get("timeout", 2)
        self.written = []
        self.replies = [b"OK PICO_ITE_EC_PROGRAMMER 2\n"]

    def reset_input_buffer(self): pass
    def write(self, data): self.written.append(data)
    def readline(self): return self.replies.pop(0) if self.replies else b""
    def close(self): self.is_open = False
    def __enter__(self): return self
    def __exit__(self, *args): self.close()
