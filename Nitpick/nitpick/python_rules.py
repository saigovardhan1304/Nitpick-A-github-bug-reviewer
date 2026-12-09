"""Conservative structural checks on the new side of each Python hunk."""

import ast
import io
import textwrap
import tokenize
import warnings
from dataclasses import dataclass

from .models import Category, Finding, Line, Severity


@dataclass
class HunkResult:
    findings: list[Finding]
    behavior_line: int | None = None
    parsed: bool = True


def _tree(source: str) -> ast.Module | None:
    if len(source) > 32_768:
        return None
    try:
        # Bound work and AST nesting before invoking the Python parser.
        for i, _ in enumerate(tokenize.generate_tokens(io.StringIO(source).readline)):
            if i >= 800:
                return None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, OverflowError, tokenize.TokenError):
        return None


def _name(node: ast.AST, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def analyze(path: str, hunk: list[Line], strict: bool) -> HunkResult:
    new_side = [line for line in hunk if line.new is not None]
    added = {line.new for line in new_side if line.kind == "+"}
    result = HunkResult([])
    if not added:
        return result
    source = textwrap.dedent("\n".join(line.text for line in new_side)) + "\n"
    tree = _tree(source)
    if tree is None:
        result.parsed = False
        return result

    def location(node: ast.AST) -> int | None:
        line = new_side[node.lineno - 1]
        return line.new if line.kind == "+" else None

    def add(node, rule, severity, category, message, fix):
        line = location(node)
        if line is not None:
            result.findings.append(Finding(path, line, severity, category, rule, message, fix))

    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.Return,
                ast.Raise,
                ast.If,
                ast.For,
                ast.While,
                ast.Match,
            ),
        ):
            line = location(node)
            if line is not None and (result.behavior_line is None or line < result.behavior_line):
                result.behavior_line = line

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    add(
                        default,
                        "python.mutable-default",
                        Severity.HIGH,
                        Category.BUG,
                        "This mutable default is shared across calls.",
                        "Use a None default and create the container inside the function.",
                    )

        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            operands = [node.left, *node.comparators]
            if isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                for operand in operands:
                    if isinstance(operand, ast.Constant) and operand.value is None:
                        add(
                            operand,
                            "python.none-comparison",
                            Severity.LOW,
                            Category.STYLE,
                            "This equality comparison involves None.",
                            "Use 'is None' or 'is not None' if the intent is an identity check.",
                        )

        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if _name(node.func.value, {"requests", "httpx"}) and node.func.attr in {
                "get",
                "post",
                "put",
                "patch",
                "delete",
                "head",
                "options",
                "request",
                "Client",
                "AsyncClient",
            }:
                for keyword in node.keywords:
                    if (
                        keyword.arg == "verify"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False
                    ):
                        add(
                            keyword,
                            "python.tls-verification",
                            Severity.HIGH,
                            Category.SECURITY,
                            "This HTTP call explicitly disables TLS certificate verification.",
                            "Keep verification enabled or configure the trusted CA bundle.",
                        )

        if isinstance(node, ast.For) and isinstance(node.iter, ast.Call):
            call = node.iter
            if (
                _name(call.func, {"list"})
                and len(call.args) == 1
                and not call.keywords
                and isinstance(call.args[0], ast.Call)
                and _name(call.args[0].func, {"range"})
            ):
                add(
                    call,
                    "python.list-range-loop",
                    Severity.MEDIUM,
                    Category.PERFORMANCE,
                    "This loop materializes a range before iterating over it.",
                    "Iterate over range(...) directly to avoid the intermediate list.",
                )

    if strict:
        for parent in ast.walk(tree):
            for _, children in ast.iter_fields(parent):
                if not isinstance(children, list):
                    continue
                previous = None
                for child in children:
                    if isinstance(child, ast.stmt):
                        if child.lineno == previous:
                            add(
                                child,
                                "python.multiple-statements",
                                Severity.LOW,
                                Category.STYLE,
                                "Multiple statements share this physical line.",
                                "Place each statement on its own line.",
                            )
                        previous = child.lineno
    return result
