"""Check that the type stubs of the compiled module are up to date."""

import ast
import re
from pathlib import Path

import hydrobricks
from hydrobricks import _hydrobricks

STUB_FILE = Path(hydrobricks.__file__).parent / "_hydrobricks.pyi"
HINT = (
    "The stubs are outdated. Regenerate them with: "
    "python -m pybind11_stubgen hydrobricks._hydrobricks -o python/src"
)
SPECIAL_METHODS = ("__init__", "__enter__", "__exit__")


def _is_checked(name):
    return not name.startswith("_") or name in SPECIAL_METHODS


def _signature(function):
    """The argument names and default values of a function definition."""
    args = function.args
    names = [arg.arg for arg in args.posonlyargs + args.args + args.kwonlyargs]
    names += [arg.arg for arg in (args.vararg, args.kwarg) if arg]
    return tuple(names), tuple(ast.unparse(default) for default in args.defaults)


def _stub_members(body):
    """Map the checked names to their signatures (empty for the attributes)."""
    members = {}
    for node in body:
        if isinstance(node, ast.FunctionDef) and _is_checked(node.name):
            signatures = members.setdefault(node.name, set())
            decorators = {ast.unparse(d) for d in node.decorator_list}
            if not decorators & {"property", f"{node.name}.setter"}:
                signatures.add(_signature(node))
        elif isinstance(node, ast.AnnAssign) and _is_checked(node.target.id):
            members[node.target.id] = set()
    return members


def _runtime_members(namespace):
    """Same as _stub_members, from the signatures pybind11 writes in the docstrings."""
    members = {}
    for name, value in namespace.items():
        if not _is_checked(name) or isinstance(value, type):
            continue
        value = getattr(value, "__func__", value)  # Static methods.
        signatures = members.setdefault(name, set())
        if callable(value):
            pattern = rf"^(?:\d+\. )?({re.escape(name)}\(.*)$"
            for line in re.findall(pattern, value.__doc__, flags=re.MULTILINE):
                if "*args, **kwargs" in line:  # Header of the overloaded functions.
                    continue
                signatures.add(_signature(ast.parse(f"def {line}: ...").body[0]))
        if name in SPECIAL_METHODS and not signatures:
            del members[name]  # Class without constructor: the default __init__.
    return members


def test_stubs_match_the_compiled_module():
    stub = ast.parse(STUB_FILE.read_text(encoding="utf-8")).body
    stub_classes = {n.name: n.body for n in stub if isinstance(n, ast.ClassDef)}
    classes = {n: v for n, v in vars(_hydrobricks).items() if isinstance(v, type)}

    assert _stub_members(stub) == _runtime_members(vars(_hydrobricks)), HINT
    assert stub_classes.keys() == classes.keys(), HINT
    for name, cls in classes.items():
        expected = _runtime_members(vars(cls))
        assert _stub_members(stub_classes[name]) == expected, f"{name}: {HINT}"
