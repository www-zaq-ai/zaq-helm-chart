"""Test real ZAQ-to-gateway managed TLS in a disposable Kind cluster."""

import argparse
import json
import time

from integration import DATABASE_NAMESPACE, main as kind_integration, run


def until(description, ready, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = ready()
        if result:
            return result
        time.sleep(2)
    raise AssertionError(f"Timed out waiting for {description}")


def exercise(images, cluster, kubectl, install, get, health):
    release = "gateway"
    deployment = release + "-zaq"
    repository, tag = images.zaq_image.rsplit(":", 1)
    values = {
        "image": {"repository": repository, "tag": tag, "appVersion": images.zaq_version, "pullPolicy": "Never"},
        "commercialGateway": {"image": images.gateway_image, "pullPolicy": "Never"},
        "database": {"host": f"postgresql.{DATABASE_NAMESPACE}.svc.cluster.local"},
        "persistence": {"size": "1Gi", "retain": False},
    }
    for image in (images.zaq_image, images.gateway_image):
        run(["kind", "load", "docker-image", image, "--name", cluster])

    def deployment_pod():
        return next(pod for pod in get("pods")["items"]
                    if pod["metadata"]["labels"].get("app.kubernetes.io/instance") == release)

    def status(container):
        return next((item for item in deployment_pod()["status"].get("containerStatuses", [])
                     if item["name"] == container), {})

    def app_exec(*command, check=True):
        return run(kubectl + ["exec", f"deployment/{deployment}", "-c", "zaq", "--", *command], check=check)

    def gateway_health():
        result = app_exec("/app/bin/zaq", "rpc", "IO.puts(Zaq.Engine.Extension.snapshot().status)", check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def verify_shared_volume():
        # Read metadata and the public manifest only. Never print credential files.
        script = """
import errno, json, os, stat
from pathlib import Path

root = Path(os.environ['ZAQ_EXTENSION_SHARED_ROOT'])
assert root == Path('/run/gateway/shared')
assert os.geteuid() == 1000
manifest = root / 'current/manifest'
paths = json.loads(manifest.read_text())
socket = root / paths['socket_path']
for directory in {root, socket.parent, manifest.parent, (root / paths['client_cert_path']).parent}:
    status = directory.stat()
    assert status.st_uid == 1000 and stat.S_IMODE(status.st_mode) == 0o700, directory
assert socket.is_socket()
for file in (manifest, socket, *(root / value for value in (
        paths['client_cert_path'], paths['client_private_key_path'], *paths['ca_cert_paths']))):
    status = file.stat()
    assert status.st_uid == 1000 and stat.S_IMODE(status.st_mode) == 0o600, file
try:
    (root / 'zaq-must-not-write').touch()
except OSError as error:
    assert error.errno == errno.EROFS, error
else:
    raise AssertionError('ZAQ wrote to the gateway volume')
print(paths['credential_generation'])
"""
        return app_exec("python3", "-c", script).stdout.strip()

    def container_id(container):
        return status(container)["containerID"].removeprefix("containerd://")

    def restart_gracefully(container):
        previous = container_id(container)
        run(["docker", "exec", node, "crictl", "stop", "--timeout", "60", previous])
        until(f"{container} restart", lambda: (
            status(container).get("ready") and container_id(container) != previous))
        until("ZAQ managed gateway health", lambda: gateway_health() == "healthy")

    print("Testing real ZAQ and gateway managed TLS over UDS", flush=True)
    install(release, values)
    health(release)
    node = deployment_pod()["spec"]["nodeName"]
    assert node in run(["kind", "get", "nodes", "--name", cluster]).stdout.splitlines()
    uid = deployment_pod()["metadata"]["uid"]
    pvc_uid = get("pvc", deployment)["metadata"]["uid"]
    app_exec("python3", "-c", "from pathlib import Path; Path('/zaq/volumes/gateway-test').touch()")
    until("ZAQ managed gateway health", lambda: gateway_health() == "healthy")
    generation = verify_shared_volume()

    print("Testing ZAQ and graceful gateway restarts within the same pod", flush=True)
    restart_gracefully("zaq")
    assert deployment_pod()["metadata"]["uid"] == uid
    assert verify_shared_volume() == generation
    restart_gracefully("commercial-gateway")
    assert deployment_pod()["metadata"]["uid"] == uid
    restarted_generation = verify_shared_volume()
    assert restarted_generation != generation

    print("Testing stale-socket refusal and pod replacement", flush=True)
    # The shell-free image cannot signal its PID from kubectl exec. Signal only
    # the real gateway process identified by CRI on this disposable Kind node.
    container = container_id("commercial-gateway")
    inspected = json.loads(run(["docker", "exec", node, "crictl", "inspect", container]).stdout)
    pid = inspected["info"]["pid"]
    assert inspected["status"]["id"] == container and type(pid) is int and pid > 1
    run(["docker", "exec", node, "kill", "-KILL", str(pid)])
    until("gateway refusal to replace a stale socket", lambda: (
        status("commercial-gateway").get("state", {}).get("waiting", {}).get("reason") == "CrashLoopBackOff"))
    until("ZAQ notices the gateway disconnect", lambda: gateway_health() in {"checking", "unreachable", "error"})
    assert deployment_pod()["metadata"]["uid"] == uid
    assert verify_shared_volume() == restarted_generation
    run(kubectl + ["rollout", "restart", f"deployment/{deployment}"])
    run(kubectl + ["rollout", "status", f"deployment/{deployment}", "--timeout=600s"])
    until("ZAQ managed gateway health after pod replacement", lambda: gateway_health() == "healthy")
    assert deployment_pod()["metadata"]["uid"] != uid
    assert verify_shared_volume() != restarted_generation

    print("Testing that disabling the gateway preserves ZAQ storage", flush=True)
    values["commercialGateway"]["image"] = ""
    install(release, values, upgrade=True)
    health(release)
    until("unconfigured ZAQ gateway state", lambda: gateway_health() == "unconfigured")
    assert {item["name"] for item in deployment_pod()["spec"]["containers"]} == {"zaq"}
    assert "gateway-shared" not in {item["name"] for item in deployment_pod()["spec"]["volumes"]}
    assert get("pvc", deployment)["metadata"]["uid"] == pvc_uid
    app_exec("test", "-f", "/zaq/volumes/gateway-test")
    print("Gateway Kind integration passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zaq-image", required=True, help="Locally available matched ZAQ image, as repository:tag")
    parser.add_argument("--zaq-version", required=True, help="Full semantic version implemented by the ZAQ image")
    parser.add_argument("--gateway-image", required=True, help="Locally available gateway image with gateway-init")
    args = parser.parse_args()
    if "@" in args.zaq_image or ":" not in args.zaq_image.rsplit("/", 1)[-1]:
        parser.error("--zaq-image must include an explicit tag; tag digest-pinned images locally first")
    kind_integration(lambda *context: exercise(args, *context))
