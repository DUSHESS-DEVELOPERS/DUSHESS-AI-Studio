import ast
import re
from math import isfinite, log


def _number(node: ast.AST) -> int | float:
    value: int | float
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        value = node.value
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _number(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
    elif isinstance(node, ast.BinOp):
        a, b = _number(node.left), _number(node.right)
        if isinstance(node.op, ast.Add):
            value = a + b
        elif isinstance(node.op, ast.Sub):
            value = a - b
        elif isinstance(node.op, ast.Mult):
            value = a * b
        elif isinstance(node.op, ast.Div):
            value = a / b
        elif isinstance(node.op, ast.Mod):
            value = a % b
        elif (
            isinstance(node.op, ast.Pow)
            and abs(b) <= 100
            and (a >= 0 or b.is_integer())
        ):
            value = a**b
        else:
            raise ValueError
    else:
        raise ValueError
    if isinstance(value, int):
        if value.bit_length() > 4096:
            raise ValueError
    elif not isfinite(value):
        raise ValueError
    return value


def calculate(expression: str) -> str:
    if len(expression) > 200 or not re.fullmatch(r"[0-9()+.\-*/,%^ ]+", expression):
        raise ValueError
    root = ast.parse(
        expression.strip().replace(",", ".").replace("^", "**"), mode="eval"
    )
    result = _number(root.body)
    return str(result) if isinstance(result, int) else format(result, ".14g")


def math_query(text: str) -> str | None:
    text = (
        text.strip()
        .rstrip("?=")
        .strip()
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
    )
    text = re.sub(
        r"^(?:посчитай|вычисли|сколько будет|calculate|what is)[:\s]+",
        "",
        text,
        flags=re.I,
    )
    percent = re.fullmatch(
        r"(\d+(?:[.,]\d+)?)\s*%\s*(?:от|of)\s*(\d+(?:[.,]\d+)?)", text, re.I
    )
    if percent:
        return f"{percent[1]} * {percent[2]} / 100"
    if re.fullmatch(r"\d{4}-\d\d?-\d\d?|\d\d?[-/]\d\d?[-/]\d{2,4}", text):
        return None
    if re.fullmatch(r"[0-9()+.\-*/,%^ ]+", text) and re.search(
        r"[\d)]\s*[-+*/%^]\s*[-+(\d]", text
    ):
        return text
    return None


def search_document(text: str, query: str) -> list[tuple[int, str]]:
    terms = set(re.findall(r"\w+", query.casefold()[:512]))
    if not terms:
        return []
    passages: list[tuple[int, str, set[str]]] = []
    freq = dict.fromkeys(terms, 0)
    total = 0
    for n, line in enumerate(text.splitlines(), 1):
        for i in range(0, len(line), 550):
            total += 1
            part = line[i : i + 550].strip()
            matches = terms.intersection(re.findall(r"\w+", part.casefold()))
            if matches:
                passages.append((n, part, matches))
                for term in matches:
                    freq[term] += 1

    def rank(item: tuple[int, str, set[str]]) -> float:
        return sum(1 + log((total + 1) / (freq[t] + 1)) for t in item[2])

    return [(n, line) for n, line, _ in sorted(passages, key=rank, reverse=True)[:3]]
