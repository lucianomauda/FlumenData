"""Network isolation seen from a client container (client network only).

By design (compose.yaml, "Networks"): a client reaches Spark Connect and the object store
and nothing of the engine side. The engine services are not on the client network, so their
names do not resolve at all; the Spark Connect container IS on it, but its driver, block
manager and UI listen on the engine-network address only.
"""

from __future__ import annotations

import os
import socket

import pytest

CONNECT_TIMEOUT = 3
_running = {s for s in os.environ.get("RUNNING_SERVICES", "").split(",") if s}


def can_connect(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
        return True
    except socket.gaierror:
        return False


def test_spark_connect_is_reachable():
    assert resolves("spark-connect")
    assert can_connect("spark-connect", 15002)


def test_object_store_is_reachable():
    assert can_connect("rustfs", 9000)


@pytest.mark.parametrize(
    ("name", "ports"),
    [
        ("hive-metastore", [9083]),
        ("spark-master", [7077, 8080, 6066]),
        ("spark-worker-1", [8081]),
        ("spark-worker-2", [8081]),
        ("spark-history", [18080]),
        ("spark-driver", [7078, 7079, 4040]),
    ],
)
def test_engine_services_are_not_reachable_by_name(name, ports):
    assert not resolves(name), f"{name} resolves from the client network: the engine network leaks"
    for port in ports:
        assert not can_connect(name, port)


@pytest.mark.skipif(
    "unity-catalog" not in _running, reason="unity-catalog is not among the running services (profile `uc` is off)"
)
def test_unity_catalog_is_not_reachable_from_the_client_network():
    """The UC API has no authentication; its only protection is the engine network (check-pins: cluster only)."""
    assert not resolves("unity-catalog"), "unity-catalog resolves from the client network: the engine network leaks"
    assert not can_connect("unity-catalog", 8080)


@pytest.mark.parametrize("port", [7077, 7078, 7079, 4040, 4041, 8080, 8081, 9083, 18080, 6066])
def test_spark_connect_container_exposes_only_the_connect_port(port):
    """Same container, client-network address: the engine ports are bound elsewhere."""
    assert not can_connect("spark-connect", port), f"spark-connect:{port} is reachable from the client network"


def test_container_has_only_the_client_network():
    """The default route and the only interface belong to one network (no engine-network address)."""
    addresses = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    assert len(addresses) == 1, f"the tests container has several addresses (several networks): {addresses}"
    connect = {a[4][0] for a in socket.getaddrinfo("spark-connect", None, socket.AF_INET)}
    assert len(connect) == 1, f"spark-connect resolves to several addresses from here: {connect}"
