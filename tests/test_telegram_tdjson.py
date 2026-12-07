import json
import pytest

from telegram.tdjson import TdJsonTransport, bundled_dll_path


class Binding:
    def __init__(self):
        self.sent = []
        self.incoming = []

    def td_create_client_id(self):
        return 7

    def td_execute(self, payload):
        return b'{"@type":"ok"}'

    def td_send(self, client_id, payload):
        self.sent.append((client_id, json.loads(payload)))

    def td_receive(self, timeout):
        return self.incoming.pop(0) if self.incoming else None


def test_transport_uses_binding_and_filters_client_id():
    binding = Binding()
    transport = TdJsonTransport(binding)
    transport.send({"@type": "getOption", "name": "version"})
    assert binding.sent == [(7, {"@type": "getOption", "name": "version"})]
    binding.incoming.append(b'{"@client_id":8,"@type":"ok"}')
    assert transport.receive() is None
    binding.incoming.append(b'{"@client_id":7,"@type":"ok"}')
    assert transport.receive() == {"@client_id": 7, "@type": "ok"}


def test_verified_native_tdlib_responds_without_account():
    if not bundled_dll_path().is_file():
        pytest.skip("Run setup-telegram to fetch the pinned native DLL")
    transport = TdJsonTransport()
    assert transport.execute({"@type": "getOption", "name": "version"})["value"] == "1.8.71"
