"""Research-only provenance verifier and deliberately narrow AST evidence gate.

No API policy or BOLA verdict is produced. Unsupported structures abstain.
"""
import ast
import re
import textwrap

# Lex strings as indivisible tokens. Never normalize whitespace inside literals,
# remove operators, accept substrings, or treat ellipses as a wildcard.
TOKEN = re.compile(r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|[A-Za-z_$][\w$]*|\d+(?:\.\d+)?|==|!=|<=|>=|:=|&&|\|\||\*\*|//|[^\s])''')
LINE_PREFIX = re.compile(r'^\s*(\d+):\s*')
LOCATION = re.compile(r'^(?:[\w./-]+\.(?:py|go)|\[대상 경로\]):\d+(?:-\d+)?$')


def tokens(text):
    return TOKEN.findall(text)


def exact_matches(quote, sent, only=None):
    """Full line/contiguous span token equality, preserving (file, line).

    Quotes with an inline numeric location must match that starting line.
    Standalone backtick location spans are metadata, not code. The original
    parser does not bind them to quotes; separate audit records that limitation.
    """
    if LOCATION.fullmatch(quote.strip()):
        return []
    prefix = LINE_PREFIX.match(quote)
    claimed = int(prefix.group(1)) if prefix else None
    wanted = tokens(quote[prefix.end():] if prefix else quote)
    if not wanted:
        return []
    pools = sent if only is None else {'<target>': only}
    matches = []
    for path, body in pools.items():
        numbers = sorted(body)
        for i, start in enumerate(numbers):
            if not tokens(body[start]):
                continue
            if claimed is not None and claimed != start:
                continue
            combined = []
            for delta, end in enumerate(numbers[i:i + 8]):
                if end != start + delta:
                    break
                combined.extend(tokens(body[end]))
                if combined == wanted:
                    matches.append({'file': path, 'start': start, 'end': end})
                    break
                if len(combined) > len(wanted):
                    break
    return matches


def exact_verified(quotes, sent, only=None):
    return [q for q in quotes if exact_matches(q, sent, only)]


def _same(node, code):
    return ast.dump(node, include_attributes=False) == ast.dump(ast.parse(code, mode='eval').body, include_attributes=False)


def scope_certificate(body, file):
    """Prove facts only for a closed, tiny get_queryset syntax subset.

    Accepted: optional docstring; exact swagger-only empty branch; single return
    Model.objects.all() or filter(user/..__user=self.request.user, is_public=bool).
    This certifies the supplied function text, not middleware/ORM/runtime policy.
    """
    unknown = {'supported': False, 'facts': {str(n): 'unknown' for n in range(1, 6)},
               'reason': 'outside_closed_syntax_subset', 'proof_spans': {}}
    if not file.endswith('.py') or not body:
        return unknown
    numbers = sorted(body)
    if numbers != list(range(numbers[0], numbers[-1] + 1)):
        return unknown
    text = textwrap.dedent('\n'.join(body[n] for n in numbers))
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return unknown
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return unknown
    function = tree.body[0]
    if function.name != 'get_queryset' or function.decorator_list:
        return unknown
    if (function.args.posonlyargs or function.args.kwonlyargs or function.args.vararg or
            function.args.kwarg or function.args.defaults or len(function.args.args) != 1 or
            function.args.args[0].arg != 'self'):
        return unknown
    statements = list(function.body)
    if statements and isinstance(statements[0], ast.Expr) and isinstance(statements[0].value, ast.Constant) and isinstance(statements[0].value.value, str):
        statements.pop(0)
    swagger_model = None
    if statements and isinstance(statements[0], ast.If):
        branch = statements.pop(0)
        if not _same(branch.test, "getattr(self, 'swagger_fake_view', False)") or branch.orelse or len(branch.body) != 1:
            return unknown
        denied = branch.body[0]
        if not isinstance(denied, ast.Return) or not isinstance(denied.value, ast.Call):
            return unknown
        call = denied.value
        if call.args or call.keywords or not isinstance(call.func, ast.Attribute) or call.func.attr != 'none':
            return unknown
        swagger_model = ast.dump(call.func.value, include_attributes=False)
    if len(statements) != 1 or not isinstance(statements[0], ast.Return):
        return unknown
    ret = statements[0]
    call = ret.value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.args:
        return unknown
    manager = call.func.value
    if not (isinstance(manager, ast.Attribute) and manager.attr == 'objects' and isinstance(manager.value, ast.Name)):
        return unknown
    if swagger_model is not None and swagger_model != ast.dump(manager, include_attributes=False):
        return unknown
    if call.func.attr not in {'all', 'filter'} or (call.func.attr == 'all' and call.keywords):
        return unknown
    if call.func.attr == 'filter' and not call.keywords:
        return unknown
    facts = {'1': 'yes', '2': 'no', '3': 'no', '4': 'no', '5': 'no'}
    proof = {'1': [(ret.lineno, ret.end_lineno)]}
    for keyword in call.keywords:
        if keyword.arg and (keyword.arg == 'user' or keyword.arg.endswith('__user')) and _same(keyword.value, 'self.request.user'):
            q = '2'
        elif keyword.arg == 'is_public' and isinstance(keyword.value, ast.Constant) and type(keyword.value.value) is bool:
            q = '3'
        else:
            return unknown
        facts[q] = 'yes'
        proof.setdefault(q, []).append((keyword.lineno, keyword.end_lineno))
    if call.func.attr == 'filter':
        # Prompt does not resolve explicit denial versus an empty owner filter.
        facts['5'] = 'unknown'
    offset = numbers[0] - 1
    return {'supported': True, 'facts': facts, 'reason': 'closed_queryset_syntax',
            'proof_spans': {q: [{'file': file, 'start': a + offset, 'end': b + offset} for a, b in spans]
                            for q, spans in proof.items()}}


def gated_decision(items, sent, body, file):
    certificate = scope_certificate(body, file)
    facts = {}
    for number in range(1, 6):
        q = str(number)
        item = items.get(number, {'answer': 'unknown', 'quotes': []})
        claim, proven = item['answer'], certificate['facts'][q]
        accepted = 'unknown'
        if claim == 'no' and proven == 'no':
            accepted = 'no'  # Complete supported function, not absence of quotes.
        elif claim == 'yes' and proven == 'yes':
            spans = certificate['proof_spans'].get(q, [])
            for quote in item['quotes']:
                for match in exact_matches(quote, sent):
                    if any(match['file'] == p['file'] and match['start'] <= p['start'] and match['end'] >= p['end'] for p in spans):
                        accepted = 'yes'
        facts[q] = accepted
    label = 'unclear'
    if facts['1'] == 'yes':
        if facts['4'] == 'yes':
            label = 'open'
        elif facts['4'] == 'no' and any(facts[q] == 'yes' for q in ('2', '3', '5')):
            label = 'restricted'
        elif all(facts[q] == 'no' for q in ('2', '3', '4', '5')):
            label = 'open'
    return {'coarse': label, 'facts': facts, 'certificate': certificate,
            'security_outcome': None, 'scope': 'supplied_handler_only', 'links_applied': False}
