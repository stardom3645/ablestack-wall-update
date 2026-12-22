"""Diplo CCVM payload paths. Paths are relative to the inspected root."""

from pathlib import PurePosixPath


WALL = "usr/share/ablestack/ablestack-wall"
RELEASES = ("diplo", "europa")
NETDIVE = "usr/share/ablestack/ablestack-netdive"
GRAFANA = WALL + "/grafana"
PROMTAIL = WALL + "/promtail"
PROMTAIL_ALIASES = {
    f"{PROMTAIL}/promtail-{role}-config.yaml": f"{PROMTAIL}/promtail-config-{role}.yaml"
    for role in ("ccvm", "cube", "scvm")
}

# Each required or optional path has a separate runtime owner in the manifest.
# Only primary executables are invoked by --probe-versions.
COMPONENTS = {
    "grafana": {
        "required": (GRAFANA + "/bin/grafana-server", GRAFANA + "/public/build/assets-manifest.json"),
        "optional": tuple(GRAFANA + "/" + path for path in (
            "VERSION", "LICENSE", "NOTICE.md", "bin/grafana", "bin/grafana-cli",
        )),
        "trees": ((GRAFANA + "/public", True),),
        "version_args": ("--version",),
    },
    "prometheus": {
        "required": (WALL + "/prometheus/prometheus", WALL + "/prometheus/promtool"),
        "optional": tuple(WALL + "/prometheus/" + name for name in ("LICENSE", "NOTICE")),
        "trees": tuple((WALL + "/prometheus/" + name, False) for name in (
            "console_libraries", "consoles",
        )),
        "version_args": ("--version",),
    },
    "loki": {
        "required": (WALL + "/loki/loki",),
        "optional": (WALL + "/loki/logcli",),
        "trees": (),
        "version_args": ("--version",),
    },
    "promtail": {
        "required": (PROMTAIL + "/promtail",) + tuple(
            PROMTAIL + "/promtail-" + role + "-config.yaml"
            for role in ("ccvm", "cube", "scvm")
        ),
        "optional": (),
        "trees": (),
        "version_args": ("--version",),
    },
    "node-exporter": {
        "required": (WALL + "/node-exporter/node_exporter",),
        "optional": (WALL + "/node-exporter/LICENSE", WALL + "/node-exporter/NOTICE"),
        "trees": (),
        "version_args": ("--version",),
    },
    "process-exporter": {
        "required": (WALL + "/process-exporter/process-exporter",),
        "optional": (WALL + "/process-exporter/LICENSE",),
        "trees": (),
        "version_args": ("--version",),
    },
    "blackbox-exporter": {
        "required": (WALL + "/blackbox-exporter/blackbox_exporter",),
        "optional": (WALL + "/blackbox-exporter/LICENSE", WALL + "/blackbox-exporter/NOTICE"),
        "trees": (),
        "version_args": ("--version",),
    },
    "netdive-analyzer": {
        "required": (NETDIVE + "/ablestack-netdive",),
        "optional": (),
        "trees": (),
        "version_args": ("version",),
    },
}
PROFILES = {
    "wall-grafana": ("grafana",),
    "wall-collector": ("prometheus", "loki", "promtail"),
    "ccvm-exporters": ("node-exporter", "process-exporter", "blackbox-exporter"),
    "netdive": ("netdive-analyzer",),
    "wall-content": ("grafana-content",),
    "wall-defaults": ("product-defaults",),
    "wall-reconfigure": (*COMPONENTS, "reconfigure-defaults", "grafana-product-db"),
}
DEFAULT_PROFILES = ("wall-grafana", "wall-collector", "ccvm-exporters", "netdive")
UNITS = {
    "grafana": "grafana-server.service",
    "prometheus": "prometheus.service",
    "loki": "loki.service",
    "promtail": "promtail.service",
    "node-exporter": "node-exporter.service",
    "process-exporter": "process-exporter.service",
    "blackbox-exporter": "blackbox-exporter.service",
    "netdive-analyzer": "netdive-analyzer.service",
}
EXECUTABLES = {
    item["required"][0] for item in COMPONENTS.values()
} | {
    GRAFANA + "/bin/grafana", GRAFANA + "/bin/grafana-cli",
    WALL + "/prometheus/promtool", WALL + "/loki/logcli",
}

# Source paths are relative to the template root. Defaults are staged under
# a separate archive prefix so an archive extraction is never an installation.
PROMETHEUS_CONFIG = WALL + "/prometheus/prometheus.yml"
INFINITY = "yesoreyeram-infinity-datasource"
PLUGIN_DIR = GRAFANA + "/data/plugins/"
PLUGIN_ROOT = PLUGIN_DIR + INFINITY
PRODUCT_PLUGINS = frozenset({INFINITY, "grafana-clock-panel", "mahendrapaipuri-dashboardreporter-app"})
WHEEL_STAGE = "dependencies/python/"
DEFAULT_POLICIES = {
    PROMETHEUS_CONFIG: "merge-prometheus-jobs",
    WALL + "/loki/loki-local-config.yaml": "merge-loki-defaults",
    WALL + "/process-exporter/process.yml": "merge-exporter-defaults",
    WALL + "/process-exporter/scvm_process.yml": "reference-scvm-only",
    WALL + "/blackbox-exporter/blackbox.yml": "merge-exporter-defaults",
    NETDIVE + "/netdive.yml": "merge-netdive-defaults",
    GRAFANA + "/conf/defaults.ini": "merge-grafana-defaults",
    "etc/sysconfig/grafana-server": "merge-environment",
}
DEFAULT_POLICIES.update({
    WALL + "/python/" + name + ".py": "review-bootstrap-source"
    for name in (
        "config_wall", "config_loki", "config_netdive", "wall_release",
        "start_services", "host_ping_test", "config_smtp", "create_admin_apikey",
        "create_noti_channel", "test_noti_channel", "update_noti_channel",
        "update_noti_json", "wall_api",
    )
})
DEFAULT_POLICIES.update({
    "etc/systemd/system/" + unit: "merge-unit-preserve-site-overrides"
    for unit in UNITS.values()
})
SEED_FILES = {
    variant: GRAFANA + "/data/grafana_" + variant + ".db"
    for variant in ("org", "gfs")
}
WALL_TLS = {
    GRAFANA + '/tls/' + name for name in ('rootCA.crt', 'wall.crt', 'wall.key', 'wall.cnf', 'wall.csr')
}
WALL_SERVING_PAIR = {GRAFANA + '/tls/' + name for name in ('wall.crt', 'wall.key')}
WALL_CONFIG = WALL + '/python/config_wall.py'
SITE_PORTS_HELPER = WALL + '/python/site_ports.py'
RECONFIGURE_REQUIRED = {
    PROMETHEUS_CONFIG, GRAFANA + "/conf/defaults.ini", WALL + "/loki/loki-local-config.yaml",
    WALL + "/process-exporter/process.yml", WALL + "/blackbox-exporter/blackbox.yml",
    NETDIVE + "/netdive.yml", "etc/sysconfig/grafana-server",
    *(WALL + "/python/" + script + ".py"
      for script in ("config_wall", "config_loki", "config_netdive", "start_services")),
    *("etc/systemd/system/" + unit for unit in UNITS.values()),
}

# Walk only declared static trees. Also filter accidental site material inside
# those trees, including previously generated release branding.
DENY_NAMES = {
    "data", "secrets", "tls", "certs", "credentials", "backups", "plugins-bundled",
    "ablestack-release.json", "wall.env", "api.key", "api.json", "notification.json",
}
DENY_SUFFIXES = {
    ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".crt", ".cer", ".p12", ".pfx",
    ".env", ".log", ".wal", ".shm", ".rpm", ".qcow2", ".oci", ".tar", ".gz",
    ".bak", ".bkp", ".zip",
}


def excluded(path):
    for part in PurePosixPath(path).parts:
        name = part.lower()
        if (
            name.startswith(".")
            or name in DENY_NAMES
            or name.endswith(".site-ports.json")
            or PurePosixPath(name).suffix in DENY_SUFFIXES
            or any(marker in name for marker in (".db-", ".sqlite-", ".db."))
        ):
            return True
    return False


def content_path(path):
    parts = PurePosixPath(path).parts
    return (
        len(parts) == 4
        and parts[0] == "content"
        and parts[1] in {"org", "gfs"}
        and parts[2] in {"dashboards", "alerts"}
        and parts[3].endswith(".json")
        and not excluded(path)
    )


def payload_allowed(component, path):
    if component == "grafana-content":
        return content_path(path)
    if component == "product-defaults":
        relative = path[len("defaults/"):]
        return (path.startswith("defaults/") and relative not in WALL_TLS
                and relative != SITE_PORTS_HELPER and default_policy(relative) is not None)
    if component == "reconfigure-defaults":
        return (path.startswith("reconfigure/")
                and default_policy(path[len("reconfigure/"):]) is not None)
    if component == "grafana-product-db":
        return any(path == "reconfigure/" + seed for seed in SEED_FILES.values())
    spec = COMPONENTS.get(component)
    return spec is not None and not excluded(path) and (
        path in spec["required"] or path in spec["optional"]
        or any(path.startswith(tree + "/") for tree, _ in spec["trees"])
    )


def default_policy(path):
    if path in WALL_TLS:
        return "install-missing-wall-tls"
    if path == SITE_PORTS_HELPER:
        return 'install-bundled-site-port-helper'
    if path.startswith(WHEEL_STAGE):
        name = path[len(WHEEL_STAGE):]
        if "/" not in name and name.endswith(".whl") and not excluded(name):
            return "stage-python-wheel"
    if path in DEFAULT_POLICIES:
        return DEFAULT_POLICIES[path]
    if path.startswith(PLUGIN_DIR):
        plugin, _, relative = path[len(PLUGIN_DIR):].partition("/")
        if plugin in PRODUCT_PLUGINS and relative and not excluded(relative):
            return "replace-product-plugin"
    if not excluded(path):
        parts = PurePosixPath(path).parts
        for unit in UNITS.values():
            parent = "etc/systemd/system/" + unit + ".d"
            if str(PurePosixPath(path).parent) == parent and path.endswith(".conf"):
                return "merge-unit-preserve-site-overrides"
        if path.startswith(GRAFANA + "/conf/provisioning/") and path.endswith((".yaml", ".yml", ".json")):
            return "review-provisioning-resources"
        if path.startswith(WALL + "/prometheus/") and path.endswith((".yaml", ".yml")):
            return "merge-approved-prometheus-rules"
    return None
