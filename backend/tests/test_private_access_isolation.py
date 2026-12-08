import importlib.util
from pathlib import Path
import pytest
spec=importlib.util.spec_from_file_location('private_isolation',Path(__file__).parents[2]/'scripts/private-access-isolation.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def test_isolation_is_scoped_to_loopback_resource_ports_and_gateway_uid():
    rules=module.commands({'proxyBindAddr':'127.0.0.1','allowPorts':[{'single':18000}]},995)
    assert rules==[['-d','127.0.0.1/32','-p','tcp','--dport','18000','-m','owner','!','--uid-owner','995','-j','REJECT']]
    with pytest.raises(ValueError):module.commands({'proxyBindAddr':'0.0.0.0','allowPorts':[{'single':18000}]},995)
    with pytest.raises(ValueError):module.commands({'proxyBindAddr':'127.0.0.1','allowPorts':[{'start':1,'end':65535}]},995)
