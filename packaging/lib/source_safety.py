"""Reject obvious site data and credentials in reviewed configuration inputs."""

import ast
import ipaddress
import re
from urllib.parse import unquote

from source_io import fail


SECRET_NAMES = re.compile(
    r"password|passwd|secret|(?:api|admin|access|private|bearer|auth|service.?account)[_-]?(?:token|key)|"
    r"authorization|credential|securejsondata|(?:^|[_-])token(?:$|[_-])",
    re.I,
)
SECRET_TEXT = re.compile(
    r"-----BEGIN (?:[A-Z ]*PRIVATE KEY|CERTIFICATE)-----"
    r"|\b(?:gh[pousr]_|github_pat_|glsa_)[A-Za-z0-9_]{16,}"
    r"|https?://[^\s/@:]+:[^\s/@]+@"
    r"|\bauthorization\b[\s:='\"]+(?:bearer|basic)[ \t]+[A-Za-z0-9+/._=-]{8,}",
    re.I,
)
ASSIGNMENT = re.compile(
    r'(?=(?<![\w.-])([\w.-]+)[ \t]*[:=][ \t]*([^\n]+))'
)
IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
IPV6 = re.compile(r"\[([0-9a-fA-F:]+)\]")


def is_secret_key(key):
    return bool(SECRET_NAMES.search(key))


def private_address(text):
    decoded = unquote(text)
    candidates = IPV4.findall(decoded) + IPV6.findall(decoded)
    for value in candidates:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.is_private and not (address.is_loopback or address.is_unspecified):
            return True
    return False


def is_literal(value):
    value = value.strip()
    if value[:1] in {"'", '"'}:
        value = value[1:]
    value = value.rstrip(" \t,;'\"")
    return (
        bool(value) and not value.startswith(("#", "${", "{{", "$("))
        and value.lower() not in {"false", "null", "none", "true"}
    )


def check_monitoring_data_removal(text):
    if (re.search(r"\brm\s+(?:-[^\s]+\s+)*(?:-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b", text)
            or re.search(r"\brmtree\s*\(", text)
            or re.search(r"\brm\b[^\n]*(?:/nfs|/wall)/(?:prometheus|loki)(?:[/\s\"']|$)", text)):
        fail('Configuration script can remove monitoring data; review the template source')


def remove_reviewed_monitoring_cleanup(text):
    """Neutralize the legacy HCI cleanup statement without changing template bytes."""
    lines = text.splitlines(keepends=True)
    reviewed = {'rm -rf cd /nfs/prometheus/ > /dev/null', 'rm -rf cd /wall/prometheus/ > /dev/null'}
    for statement in ast.walk(ast.parse(text)):
        if not isinstance(statement, ast.Expr) or statement.lineno != statement.end_lineno:
            continue
        call = statement.value
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name) and call.func.value.id == 'os'
                and call.func.attr == 'system' and len(call.args) == 1 and not call.keywords
                and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str)
                and call.args[0].value in reviewed):
            line = lines[statement.lineno - 1]
            indentation = line[:len(line) - len(line.lstrip())]
            tail = line[statement.end_col_offset:].strip()
            if statement.col_offset == len(indentation) and (not tail or tail.startswith('#')):
                lines[statement.lineno - 1] = indentation + 'pass\n'
    result = ''.join(lines)
    check_monitoring_data_removal(result)
    return result


def inspect_text(text, relative, *, assignments=True, allow_private_addresses=False):
    if SECRET_TEXT.search(text) or (not allow_private_addresses and private_address(text)):
        fail(f"Credential or site address in reviewed input: {relative}")
    if assignments and any(
        is_secret_key(name) and is_literal(value)
        for name, value in ASSIGNMENT.findall(text)
    ):
        fail(f"Credential-like assignment in reviewed input: {relative}")


def inspect_api_script(text, relative, *, allow_private_addresses=False):
    """Distinguish runtime token references from credentials stored in Python source."""
    inspect_text(text, relative, assignments=False, allow_private_addresses=allow_private_addresses)
    try:
        tree = ast.parse(text)
    except SyntaxError as error:
        fail(f"Cannot parse the reviewed Python source: {relative}:{error.lineno}")

    def string_value(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = string_value(node.left), string_value(node.right)
            if left is not None and right is not None:
                return left + right
        return None

    def check(key, value):
        if key and (is_secret_key(key) or key.lower() == 'authorization') and string_value(value):
            fail(f"Literal credential in reviewed Wall API script: {relative}")

    for node in ast.walk(tree):
        if isinstance(node, ast.keyword):
            check(node.arg, node.value)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                check(string_value(key), value)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    check(target.id, node.value)
                elif isinstance(target, ast.Attribute):
                    check(target.attr, node.value)
                elif isinstance(target, ast.Subscript):
                    check(string_value(target.slice), node.value)


def inspect_model(model, relative, *, allow_private_addresses=False):
    pending = [model]
    visited = set()
    while pending:
        value = pending.pop()
        if isinstance(value, (dict, list)):
            if id(value) in visited:
                continue
            visited.add(id(value))
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(key, str) and is_secret_key(key) and child:
                    fail(f"Sensitive field in reviewed input: {relative}")
                pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str):
            inspect_text(value, relative, allow_private_addresses=allow_private_addresses)


def python_imports(text, relative):
    try:
        model = ast.parse(text)
    except SyntaxError as error:
        fail(f"Cannot parse the reviewed Python source: {relative}:{error.lineno}")
    modules = set()
    for node in ast.walk(model):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
        elif isinstance(node, ast.keyword) and node.arg and is_secret_key(node.arg):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and node.value.value:
                fail(f"Literal credential argument in reviewed Python source: {relative}")
    return sorted(modules)
