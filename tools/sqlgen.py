"""Turn a SkQE rule expression into SQL over a `skqe build-db` database.

Only expressions that translate exactly are translated; anything else returns None and the
page offers a plain listing of the values instead.
"""
import ast


class Unsupported(Exception):
    pass


def q(name):
    return '"%s"' % name.replace('"', '""')


def lit(value):
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, str):
        return "'%s'" % value.replace("'", "''")
    if isinstance(value, int) and abs(value) >= 2 ** 63:
        raise Unsupported("integer too large")
    return repr(value)


def const(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -const(node.operand)
    raise Unsupported("not a constant")


class Translator:
    def __init__(self, value, others, options):
        self.value = value      # column info of the judged value, or None
        self.others = others    # reference name -> column info
        self.options = options  # [[number, label]] of an enum held as text
        self.used = []

    def column(self, info):
        if info is None:
            raise Unsupported("no column")
        if self.value is not None and info["table"] != self.value["table"]:
            raise Unsupported("columns in different tables")
        if info not in self.used:
            self.used.append(info)
        return "c." + q(info["column"])

    def info(self, node):
        """The column a node reads directly, or None."""
        if isinstance(node, ast.Name) and node.id == "v":
            return self.value
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "f":
            return self.others.get(node.args[0].value)
        return None

    def label(self, number):
        for n, text in self.options:
            if n == number:
                return text
        if not isinstance(number, int) or number < 0:
            raise Unsupported("unnamed value")
        return "0x%X" % number

    def is_text_enum(self, info):
        return info is not None and info["type"] == "TEXT" and info is self.value and bool(self.options)

    def go(self, node):
        if isinstance(node, ast.BoolOp):
            op = " AND " if isinstance(node.op, ast.And) else " OR "
            return "(" + op.join(self.go(v) for v in node.values) + ")"
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.Not):
                return "(NOT %s)" % self.go(node.operand)
            if isinstance(node.op, ast.USub):
                return "-%s" % self.go(node.operand)
            if isinstance(node.op, ast.Invert):
                return "~%s" % self.go(node.operand)
        if isinstance(node, ast.Compare):
            return self.compare(node)
        if isinstance(node, ast.BinOp):
            ops = {ast.BitAnd: "&", ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.BitOr: "|", ast.RShift: ">>"}
            op = ops.get(type(node.op))
            if not op:
                raise Unsupported("operator")
            for side in (node.left, node.right):
                i = self.info(side)
                if op in ("&", "|", ">>") and i is not None and i["type"] != "INTEGER":
                    raise Unsupported("bit operation on a non-integer column")
            return "(%s %s %s)" % (self.go(node.left), op, self.go(node.right))
        if isinstance(node, ast.IfExp):
            return "(CASE WHEN %s THEN %s ELSE %s END)" % (
                self.go(node.test), self.go(node.body), self.go(node.orelse))
        if isinstance(node, ast.Constant):
            if node.value is None:
                return "NULL"
            return lit(node.value)
        if isinstance(node, ast.Name) and node.id == "v":
            info = self.value
            if info is not None and info["type"] == "TEXT" and self.options:
                raise Unsupported("enum names used as a number")
            return self.column(info)
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", "")
            if name == "f":
                return self.column(self.others.get(node.args[0].value))
            if name == "int":
                return "CAST(%s AS INTEGER)" % self.go(node.args[0])
            if name == "abs":
                return "abs(%s)" % self.go(node.args[0])
            if name == "has":
                return "(%s IS NOT NULL)" % self.column(self.others.get(node.args[0].value))
        raise Unsupported(type(node).__name__)

    def compare(self, node):
        parts = []
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            parts.append(self.pair(left, op, right))
            left = right
        return parts[0] if len(parts) == 1 else "(" + " AND ".join(parts) + ")"

    def pair(self, left, op, right):
        # target_type(x) in {...}
        if isinstance(left, ast.Call) and getattr(left.func, "id", "") == "target_type":
            target = self.go(left.args[0])
            if isinstance(op, (ast.In, ast.NotIn)):
                types = [const(e) for e in right.elts]
            elif isinstance(op, (ast.Eq, ast.NotEq)):
                types = [const(right)]
            else:
                raise Unsupported("comparison of a type")
            exists = ("EXISTS (SELECT 1 FROM forms t WHERE t.form_key = %s AND t.is_winner = 1 AND t.type IN (%s))"
                      % (target, ", ".join(lit(t) for t in types)))
            return "NOT " + exists if isinstance(op, (ast.NotIn, ast.NotEq)) else exists
        if isinstance(op, (ast.Is, ast.IsNot)):
            if not (isinstance(right, ast.Constant) and right.value is None):
                raise Unsupported("is")
            info = self.info(left)
            column = self.column(info)
            return "(%s IS %sNULL)" % (column, "NOT " if isinstance(op, ast.IsNot) else "")
        info = self.info(left)
        if self.is_text_enum(info):
            if isinstance(op, (ast.In, ast.NotIn)):
                names = [self.label(const(e)) for e in right.elts]
                word = "IN" if isinstance(op, ast.In) else "NOT IN"
                return "%s %s (%s)" % (self.column(info), word, ", ".join(lit(n) for n in names))
            if isinstance(op, (ast.Eq, ast.NotEq)):
                word = "=" if isinstance(op, ast.Eq) else "<>"
                return "%s %s %s" % (self.column(info), word, lit(self.label(const(right))))
            raise Unsupported("order of enum names")
        if isinstance(op, (ast.In, ast.NotIn)):
            if not isinstance(right, (ast.Set, ast.Tuple, ast.List)):
                raise Unsupported("membership")
            word = "IN" if isinstance(op, ast.In) else "NOT IN"
            return "%s %s (%s)" % (self.go(left), word, ", ".join(lit(const(e)) for e in right.elts))
        # x % 1 == 0 on a real column
        if (isinstance(left, ast.BinOp) and isinstance(left.op, ast.Mod) and isinstance(op, ast.Eq)
                and const(left.right) == 1 and const(right) == 0):
            x = self.go(left.left)
            return "%s = CAST(%s AS INTEGER)" % (x, x)
        ops = {ast.Eq: "=", ast.NotEq: "<>", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
        # "a <= v" where v is an enum held as text: list the names of the range
        rinfo = self.info(right)
        if self.is_text_enum(rinfo):
            raise Unsupported("order of enum names")
        return "%s %s %s" % (self.go(left), ops[type(op)], self.go(right))


def enum_range(tree, translator):
    """lo <= v <= hi on an enum held as text becomes a list of names."""
    body = tree.body
    if not (isinstance(body, ast.Compare) and len(body.ops) == 2
            and all(isinstance(o, ast.LtE) for o in body.ops)
            and isinstance(body.comparators[0], ast.Name)):
        return None
    if not translator.is_text_enum(translator.value):
        return None
    lo, hi = const(body.left), const(body.comparators[1])
    if not (isinstance(lo, int) and isinstance(hi, int) and 0 <= hi - lo <= 64):
        return None
    names = [translator.label(n) for n in range(lo, hi + 1)]
    return "%s IN (%s)" % (translator.column(translator.value), ", ".join(lit(n) for n in names))


FORM = ("(SELECT name FROM plugins WHERE plugin_no = c.form_key >> 24) || ':' || "
        "printf('%06X', c.form_key & 0xFFFFFF)")


def select(columns, where):
    table = columns[0]["table"]
    cols = ", ".join("c.%s" % q(c["column"]) for c in columns)
    return ("SELECT %s AS form,\n       p.name AS in_plugin, %s\nFROM %s c\n"
            "JOIN plugins p ON p.plugin_no = c.plugin_no\nWHERE %s;" % (FORM, cols, q(table), where))


def rule_sql(expr, value, others, options):
    """(sql, exact, has_target_type). sql lists the values that break the rule, or None."""
    translator = Translator(value, others, options)
    if value is None:
        return None, False, False
    try:
        tree = ast.parse(expr.strip(), mode="eval")
        ok = enum_range(tree, translator)
        if ok is None:
            ok = translator.go(tree.body)
        guard = "c.%s IS NOT NULL AND " % q(value["column"])
        where = "%sNOT (%s)" % (guard, ok)
        refs = "target_type" in expr
        columns = [value] + [c for c in translator.used if c is not value]
        return select(columns, where), True, refs
    except (Unsupported, SyntaxError, KeyError, AttributeError, TypeError):
        return None, False, False


def listing_sql(value):
    return select([value], "c.%s IS NOT NULL" % q(value["column"]))
