"""AST identities for the advisory map; no scanned module is imported or executed."""
from __future__ import annotations

import ast
from collections import defaultdict
from hashlib import sha256
import json
import symtable


def ast_fingerprint(node):
    return sha256(ast.dump(node, annotate_fields=True, include_attributes=False).encode()).hexdigest()


class AnchorSource:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.tree = ast.parse(text)
        self.symbols = defaultdict(list)
        self.module_bindings = defaultdict(list)
        self.module_guards = {}
        self.hashes = {}
        self.contexts = {}
        self.symbol_tables = defaultdict(list)
        def tables(table, prefix=''):
            self.symbol_tables[prefix].append(table)
            for child in table.get_children():
                tables(child, (prefix+'.' if prefix else '')+child.get_name())
        tables(symtable.symtable(text, '<capability-map-source>', 'exec'))
        def visit(node, scope=()):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scope = (*scope, node.name)
                self.symbols['.'.join(scope)].append(node)
            for child in ast.iter_child_nodes(node):
                visit(child, scope)
        visit(self.tree)
        def module_nodes(nodes, guards=()):
            for node in nodes:
                yield node, guards
                if isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While, ast.Match)):
                    for field in ('body', 'orelse', 'finalbody'):
                        yield from module_nodes(getattr(node, field, []), (*guards, node))
                    for handler in getattr(node, 'handlers', []):
                        yield from module_nodes(handler.body, (*guards, node))
        for node, guards in module_nodes(self.tree.body):
            if guards:
                self.module_guards[id(node)] = guards
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.module_bindings[node.name].append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    self.module_bindings[alias.asname or alias.name.split('.')[0]].append(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name):
                            self.module_bindings[name.id].append(node)

    def fingerprint(self, node):
        if id(node) not in self.hashes:
            self.hashes[id(node)] = ast_fingerprint(node)
        return self.hashes[id(node)]

    def context(self, symbol, node):
        if symbol in self.contexts:
            return self.contexts[symbol]
        # Python's own lexical table distinguishes parameters/locals/closures
        # from globals. A new unrelated global with the same spelling as an
        # existing parameter must not spuriously invalidate the review.
        names = set()
        def global_names(table):
            names.update(s.get_name() for s in table.get_symbols() if s.is_global() and s.is_referenced())
            for child in table.get_children(): global_names(child)
        for table in self.symbol_tables.get(symbol, []): global_names(table)
        expressions = list(getattr(node,'decorator_list',[]))
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
            expressions += [*node.args.defaults,*[n for n in node.args.kw_defaults if n],
                            *[a.annotation for a in ast.walk(node.args) if isinstance(a,ast.arg) and a.annotation]]
            if node.returns:expressions.append(node.returns)
        names.update(n.id for expr in expressions for n in ast.walk(expr) if isinstance(n,ast.Name))
        def binding(n):
            value = self.fingerprint(n)
            guards = self.module_guards.get(id(n), ())
            return value if not guards else value + ':' + ':'.join(self.fingerprint(g) for g in guards)
        bindings = [(name, [binding(n) for n in self.module_bindings[name]])
                    for name in sorted(names) if name in self.module_bindings]
        # A local method can retain its spelling while its implementation changes.
        cls = symbol.rpartition('.')[0]
        for call in ast.walk(node):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) and call.func.value.id in {'self', 'cls'}:
                target = cls + '.' + call.func.attr
                bindings.append((target, [self.fingerprint(n) for n in self.symbols.get(target, [])]))
        result = sha256(json.dumps(sorted(bindings), sort_keys=True).encode()).hexdigest()
        self.contexts[symbol] = result
        return result

    @staticmethod
    def paths(node, path=()):
        yield path, node
        for key, value in ast.iter_fields(node):
            if isinstance(value, ast.AST):
                yield from AnchorSource.paths(value, (*path, key))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    if isinstance(child, ast.AST):
                        yield from AnchorSource.paths(child, (*path, key, index))

    def pin(self, symbol, line):
        matches = self.symbols.get(symbol, [])
        if len(matches) != 1:
            raise ValueError('ANCHOR_SYMBOL_NOT_UNIQUE: ' + symbol)
        node = matches[0]
        candidates = [(path, n) for path, n in self.paths(node) if isinstance(n, ast.stmt)
                      and n.lineno <= line <= n.end_lineno]
        if not candidates:
            raise ValueError('ANCHOR_STATEMENT_NOT_IN_SYMBOL')
        path, statement = max(candidates, key=lambda item: len(item[0]))
        return {'version': 1, 'symbol': symbol, 'symbol_ast_sha256': self.fingerprint(node),
                'context_sha256': self.context(symbol, node), 'statement_path': list(path),
                'statement_ast_sha256': self.fingerprint(statement),
                'line_offset': line - statement.lineno}

    def check(self, pin):
        matches = self.symbols.get(pin['symbol'], [])
        if len(matches) != 1:
            return 'AMBIGUOUS_OR_MISSING_SYMBOL', None
        node = matches[0]
        if self.fingerprint(node) != pin['symbol_ast_sha256']:
            return 'SYMBOL_SEMANTICS_CHANGED', None
        if self.context(pin['symbol'], node) != pin['context_sha256']:
            return 'NAME_BINDING_OR_TARGET_CHANGED', None
        statement = node
        try:
            for key in pin['statement_path']:
                statement = statement[key] if isinstance(key, int) else getattr(statement, key)
        except (AttributeError, IndexError, TypeError):
            return 'STATEMENT_IDENTITY_CHANGED', None
        if self.fingerprint(statement) != pin['statement_ast_sha256']:
            return 'STATEMENT_SEMANTICS_CHANGED', None
        line = statement.lineno + pin['line_offset']
        if line > statement.end_lineno:
            return 'STATEMENT_LOCATION_CHANGED', None
        return 'PINNED_STATEMENT_MATCHED', line


def _source_model(root, path, cache):
    if path not in cache:
        try:
            raw=(root/path).read_bytes()
            model=AnchorSource(raw.decode('utf-8-sig'))
            model.source_sha256=sha256(raw).hexdigest()
            cache[path]=model
        except (OSError,UnicodeError,SyntaxError):
            cache[path]=None
    return cache[path]


def pin_static_targets(root, step, by_path, cache):
    """Explicit review helper. Generation never updates these stored pins."""
    source=by_path[step['path']]
    symbol=step.get('semantic_anchor',{}).get('symbol',step.get('symbol',''))
    targets={}
    for row in source.get('call_references',[]):
        if row[3] and (row[0]==symbol or row[0].startswith(symbol+'.')):
            record=by_path[row[3]]
            matches=[d for d in record['definitions'] if d['id']==row[4]]
            if len(matches)!=1:continue
            definition=matches[0];model=_source_model(root,row[3],cache)
            if model is None or model.source_sha256!=record['sha256']:
                raise ValueError('SOURCE_CHANGED_DURING_TARGET_REVIEW')
            targets[(row[3],definition['qualified_name'])]={
                'path':row[3],'symbol':definition['qualified_name'],
                'semantic_sha256':definition['semantic_sha256'],
                'context_sha256':model.context(definition['qualified_name'],model.symbols[definition['qualified_name']][0]),
                'source_sha256':record['sha256']}
    return [targets[key] for key in sorted(targets)]


def project_anchor(root, step, record, cache, by_path=None):
    result = dict(step)
    result['source_check'] = 'SOURCE_UNAVAILABLE'
    if record is None:
        return result
    result['current_source_sha256'] = record['sha256']
    source = _source_model(root,step['path'],cache)
    if source is None:
        return result
    if source.source_sha256!=record['sha256']:
        result['source_check']='SOURCE_CHANGED_DURING_INDEXING'
        return result
    if step.get('semantic_anchor'):
        state, line = source.check(step['semantic_anchor'])
        result.update(source_check=state, anchor_mode='EXACT_SYMBOL_AST_STATEMENT_AND_BINDINGS',
                      file_check='UNCHANGED' if record['sha256'] == step.get('source_sha256') else 'FILE_CHANGED')
        if line:
            current = source.lines[line-1].strip()
            if current != step.get('statement'):
                result['source_check'] = 'STATEMENT_PRESENTATION_CHANGED_REVIEW_REQUIRED'
            result.update(reviewed_line=step['line'], line=line, statement=current)
    elif record['sha256'] != step.get('source_sha256'):
        result['source_check'] = 'SOURCE_CHANGED_SINCE_REVIEW'
    else:
        line = step.get('line', 0)
        result['source_check'] = ('PINNED_STATEMENT_MATCHED' if 0 < line <= len(source.lines)
                                  and source.lines[line-1].strip() == step.get('statement') else 'STATEMENT_MISMATCH')
        result['anchor_mode'] = 'LEGACY_FULL_FILE_PIN'
    if result['source_check']=='PINNED_STATEMENT_MATCHED':
        conflicts = {'AMBIGUOUS_IMPORT_BINDING','IMPORT_TARGET_UNAVAILABLE_OR_AMBIGUOUS','WILDCARD_IMPORT_MAY_SHADOW_BINDING','AMBIGUOUS_CALLABLE_IDENTITY','CONDITIONAL_CALLABLE_IDENTITY'}
        if any(row[2]==result.get('line') and row[5] in conflicts for row in record.get('call_references', [])):
            result['source_check']='CALL_TARGET_BINDING_UNPROVEN'
    if result['source_check']=='PINNED_STATEMENT_MATCHED' and by_path is not None:
        for target in step.get('static_targets',[]):
            target_record=by_path.get(target['path'])
            definitions=[d for d in target_record['definitions'] if d['qualified_name']==target['symbol']] if target_record else []
            if len(definitions)!=1:
                result['source_check']='STATIC_TARGET_IDENTITY_UNPROVEN';break
            model=_source_model(root,target['path'],cache)
            if model is None or model.source_sha256!=target_record['sha256']:
                result['source_check']='STATIC_TARGET_SOURCE_UNAVAILABLE';break
            node=model.symbols[target['symbol']][0]
            if (definitions[0]['semantic_sha256']!=target['semantic_sha256'] or
                model.context(target['symbol'],node)!=target['context_sha256']):
                result['source_check']='STATIC_TARGET_SEMANTICS_OR_BINDING_CHANGED';break
    return result


def resolve_call_navigation(records, import_edges):
    """Resolve explicit AST references only. Attribute dispatch stays UNKNOWN."""
    by_path = {r['path']: r for r in records}
    imports = defaultdict(dict)
    for edge in import_edges:
        imports[edge['from'][5:]][(edge['line'], edge.get('import_module'), edge['imported_symbol'])] = edge['to'][5:]
    callable_index = {}
    for record in records:
        definitions = defaultdict(list)
        for definition in record['definitions']:
            definitions[definition['qualified_name']].append(definition)
        callable_index[record['path']] = definitions
    aggregate = {}
    unresolved = defaultdict(int)
    for record in records:
        definitions = defaultdict(list)
        for definition in record['definitions']:
            definitions[definition['qualified_name']].append(definition)
        aliases = defaultdict(list)
        unavailable_aliases = set()
        for item in record['imports']:
            target = imports[record['path']].get((item['line'], item['module'], item['symbol']))
            if target:
                name = item['alias'] or item['symbol'] or item['module'].split('.')[0]
                aliases[name].append((target, item['symbol'], item.get('scope', ''), item))
            elif item['module'].startswith(('automation_studio','dev_harness')) or item.get('level'):
                unavailable_aliases.add(item['alias'] or item['symbol'] or item['module'].split('.')[0])
        rows = []
        for scope, expression, line in record['call_sites']:
            target_path, target_name, reason = None, None, 'DYNAMIC_ATTRIBUTE_OR_VALUE'
            parts = expression.split('.')
            bindings = record.get('local_bindings', {}).get(scope, [])
            shadowed = parts[0] in bindings
            if parts[0] in {'self', 'cls'} and len(parts) == 2 and scope.rpartition('.')[0]:
                target_path, target_name = record['path'], scope.rpartition('.')[0] + '.' + parts[1]
                reason = 'LOCAL_METHOD_REFERENCE_NOT_DISPATCH_PROOF'
            elif not shadowed and parts[0] in aliases:
                matches = [a for a in aliases[parts[0]] if not a[2] or scope == a[2] or scope.startswith(a[2]+'.')]
                if len(matches) == 1 and len(definitions.get(parts[0], [])) <= 1 and not matches[0][3].get('conditional'):
                    target_path, imported, _, item = matches[0]
                    tail = parts[1:]
                    if imported not in (None, '*'):
                        target_name = '.'.join([imported, *tail])
                    elif item['alias']:
                        target_name = '.'.join(tail)
                    else:
                        prefix = item['module'].split('.')
                        target_name = '.'.join(parts[len(prefix):]) if parts[:len(prefix)] == prefix else None
                    reason = 'EXPLICIT_IMPORT_REFERENCE_NOT_RUNTIME_PROOF'
                else:
                    reason = 'AMBIGUOUS_IMPORT_BINDING'
            elif not shadowed and parts[0] in unavailable_aliases:
                reason = 'IMPORT_TARGET_UNAVAILABLE_OR_AMBIGUOUS'
            elif len(parts) == 1 and not shadowed:
                if any(item['symbol']=='*' for item in record['imports']):
                    reason = 'WILDCARD_IMPORT_MAY_SHADOW_BINDING'
                else:
                    target_path, target_name = record['path'], expression
                    reason = 'LOCAL_FUNCTION_REFERENCE_NOT_RUNTIME_PROOF'
            if target_path and target_name:
                matches = callable_index[target_path].get(target_name, [])
                if len(matches) == 1 and matches[0]['kind'] in {'class', 'function', 'async_function'} and not matches[0].get('conditional'):
                    target = matches[0]
                    rows.append([scope, expression, line, target_path, target['id'], reason])
                    key = (record['path'], target_path)
                    row = aggregate.setdefault(key, {'from': record['path'], 'to': target_path,
                        'kind': 'ast_callable_reference', 'count': 0, 'sites': [],
                        'proof': 'STATIC_POTENTIAL_REFERENCE_NOT_OBSERVED_DISPATCH'})
                    row['count'] += 1
                    if len(row['sites']) < 5:
                        row['sites'].append([scope, expression, line, target_name])
                    continue
                reason = ('AMBIGUOUS_CALLABLE_IDENTITY' if len(matches)>1 else
                          'CONDITIONAL_CALLABLE_IDENTITY' if matches and matches[0].get('conditional') else
                          'AMBIGUOUS_OR_UNRESOLVED_CALLABLE')
            if shadowed and parts[0] not in {'self', 'cls'}:
                reason = 'LOCAL_PARAMETER_OR_ASSIGNMENT_SHADOWS_NAME'
            rows.append([scope, expression, line, None, None, reason])
            unresolved[reason] += 1
        record['call_references'] = rows
    return [aggregate[k] for k in sorted(aggregate)], dict(sorted(unresolved.items()))


DEFINITION_COLUMNS = ('qualified_name','kind','line','end_line','occurrence','public','semantic_sha256','conditional')


def encode_source_index(index):
    """Columnar disk representation, retaining stable IDs without repeating them.

    The existing build API remains expanded. Only generated JSON is encoded;
    decoding never imports source or grants product authority.
    """
    reasons = sorted({row[5] for record in index['files'] for row in record.get('call_references', [])})
    targets = sorted({row[4] for record in index['files'] for row in record.get('call_references', []) if row[4]})
    reason_ids = {name:n for n,name in enumerate(reasons)}
    target_ids = {name:n for n,name in enumerate(targets)}
    result = {**index, 'encoding': {**index['encoding'], 'disk_tables': {
        'definitions': list(DEFINITION_COLUMNS), 'symbols':'row indices into same-file definitions; public=true',
        'symbol_id':'symbol:{path}:{qualified_name}#{occurrence}',
        'call_resolution':'aligned with call_sites; integer=unknown reason; [target_symbol_index,reason_index]=static reference',
        'call_reference_reasons': reasons, 'call_reference_target_symbols': targets,
        'local_bindings':'analysis-only; unknown resolution reasons retained, not duplicated on disk'}}, 'files': []}
    for record in index['files']:
        row = {key:value for key,value in record.items() if key not in {'definitions','symbols','call_references','local_bindings'}}
        row['definitions'] = [[definition.get(key) for key in DEFINITION_COLUMNS] for definition in record['definitions']]
        row['symbols'] = [n for n,definition in enumerate(record['definitions']) if definition['public']]
        row['call_resolution'] = [[target_ids[ref[4]],reason_ids[ref[5]]] if ref[4] else reason_ids[ref[5]] for ref in record.get('call_references', [])]
        result['files'].append(row)
    return result


def decoded_definitions(index, record):
    table = index.get('encoding',{}).get('disk_tables')
    if not table:
        return record['definitions']
    result = []
    for row in record['definitions']:
        definition = dict(zip(table['definitions'],row))
        name = definition['qualified_name']
        definition.update(name=name.rsplit('.',1)[-1],id=f"symbol:{record['path']}:{name}#{definition['occurrence']}")
        result.append(definition)
    return result


def decoded_call_references(index, record):
    table = index.get('encoding',{}).get('disk_tables')
    if not table:
        return record.get('call_references', [])
    if len(record['call_sites']) != len(record['call_resolution']):
        raise ValueError('CORRUPT_CALL_RESOLUTION_TABLE')
    result = []
    for site,resolution in zip(record['call_sites'],record['call_resolution']):
        if isinstance(resolution,list):
            target = table['call_reference_target_symbols'][resolution[0]]
            result.append([*site,target.split(':',2)[1],target,table['call_reference_reasons'][resolution[1]]])
        else:
            result.append([*site,None,None,table['call_reference_reasons'][resolution]])
    return result
