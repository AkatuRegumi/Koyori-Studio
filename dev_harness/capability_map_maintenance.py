"""Maintenance projections over the existing map, not another registry or scanner."""
from collections import Counter, defaultdict, deque
from fnmatch import fnmatchcase
import ast
import json
from .ast_index import read_python_tree


def read_existing_tooling_declarations(root):
    """Read literal existing compatibility/CLI metadata; never import its targets."""
    source = 'automation_studio/runtime_plan/compat_exports.py'
    targets = set()
    if (root/source).is_file():
        _, tree, failure = read_python_tree(root/source)
        if tree and not failure:
            for node in tree.body:
                name = (node.target.id if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                        else node.targets[0].id if isinstance(node, ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0], ast.Name) else '')
                if name in {'LAZY_COMPAT_EXPORTS', 'LAZY_TOOLING_MODULES'}:
                    try:
                        value = ast.literal_eval(node.value)
                    except (ValueError, TypeError, SyntaxError):
                        continue
                    modules = [v[0] for v in value.values()] if isinstance(value, dict) else value
                    targets.update(m.replace('.', '/')+'.py' for m in modules if isinstance(m,str) and m.startswith('automation_studio.'))
    manifests = []
    tooling_owners = set()
    for path in ('automation_studio/cli/legacy_disposition.json', 'automation_studio/cli/command_manifest.json'):
        try:
            value = json.loads((root/path).read_text(encoding='utf-8'))
            counts = Counter(row.get('authority_class', row.get('category', 'UNKNOWN')) for row in value.get('entries', []))
            for row in value.get('entries', []):
                if row.get('authority_class')=='NON_PRODUCT_TOOLING':
                    module = row.get('owner_module', row.get('target_owner_module', ''))
                    if module.startswith('automation_studio.'):
                        tooling_owners.add(module.replace('.', '/')+'.py')
            manifests.append({'path':path,'schema':value.get('schema'),'entry_count':len(value.get('entries', [])), 'authority_classes':dict(sorted(counts.items()))})
        except (OSError, ValueError, TypeError):
            manifests.append({'path':path,'status':'UNAVAILABLE_OR_UNPARSED'})
    return {'lazy_source':source,'lazy_target_paths':sorted(targets), 'manifests':manifests,
            'tooling_owner_paths':sorted(tooling_owners),
            'qualification':'EXISTING_DECLARATIONS_ONLY_NOT_ACTIVE_IMPORT_OR_RETIRED_STATUS'}


def enrich_maintenance_map(index, graph, annotations):
    by_id = {f['id']: f for f in graph['features']}
    for feature in graph['features']:
        parent = feature['parent_id']
        if parent and parent not in by_id:
            raise ValueError('FEATURE_PARENT_NOT_FOUND: ' + parent)
        trail, current = set(), feature
        while current.get('parent_id'):
            if current['id'] in trail:
                raise ValueError('FEATURE_PARENT_CYCLE')
            trail.add(current['id']); current = by_id[current['parent_id']]
        feature['depth'] = len(trail) + 1
        feature['children'] = sorted(f['id'] for f in graph['features'] if f['parent_id'] == feature['id'])
        feature['node_kind'] = 'CAPABILITY_GROUP' if feature['children'] else 'PRODUCT_FEATURE'
    roots, owners, members, test_members = set(), defaultdict(set), defaultdict(set), defaultdict(set)
    symbols, file_anchors = defaultdict(set), defaultdict(set)
    for feature in graph['features']:
        for path in feature['files']: members[path].add(feature['id'])
        for path in feature['test_files']: test_members[path].add(feature['id'])
        for ref in feature['owners']:
            if ref['status'] == 'SYMBOL_LOCATED': owners[ref['path']].add(feature['id'])
        for ref in [*feature['owners'], *feature['user_entries']]:
            if ref['status'] == 'SYMBOL_LOCATED' and not ref['path'].startswith(('tools/', 'dev_harness/')):
                roots.add(ref['path'])
        for ref in [*feature['entries'], *feature['owners'], *feature['user_entries']]:
            if ref.get('qualified_name'):
                symbols[ref['path']+'::'+ref['qualified_name']].add(feature['id'])
                file_anchors[ref['path']].add(feature['id'])
    adjacency, incoming = defaultdict(set), defaultdict(set)
    for edge in graph['edges']:
        if edge['kind'] == 'static_import':
            src, dst = edge['from'][5:], edge['to'][5:]
            adjacency[src].add(dst); incoming[dst].add(src)
    tooling_roots = set(index.get('tooling_declarations', {}).get('tooling_owner_paths', []))
    reached, queue, via = set(roots)-tooling_roots, deque(sorted(set(roots)-tooling_roots)), {}
    while queue:
        source = queue.popleft()
        for target in sorted(adjacency[source]):
            if target in tooling_roots:
                continue
            if target not in reached:
                reached.add(target); via[target] = source; queue.append(target)
    tooling_reached, pending = set(tooling_roots), deque(sorted(tooling_roots))
    while pending:
        source = pending.popleft()
        for target in sorted(adjacency[source]):
            if target not in tooling_reached:
                tooling_reached.add(target); pending.append(target)
    classifications = {}
    rules = annotations.get('file_classification_rules', [])
    compatibility = set(index.get('tooling_declarations', {}).get('lazy_target_paths', []))
    for record in index['files']:
        path = record['path']
        reasons = []
        if record['role'] == 'test':
            category, reasons = 'VALIDATION_CARRIER', ['TEST_DIRECTORY_NOT_PRODUCT_AUTHORITY']
        elif owners[path]:
            category, reasons = 'PRODUCT_OWNER_ANCHORED', ['EXACT_OWNER_SYMBOL: '+', '.join(sorted(owners[path]))]
        elif path in reached and record['role'] == 'product_source':
            category, reasons = 'PRODUCT_STATIC_DEPENDENCY', ['REACHABLE_FROM_SOURCE_ANCHOR_NOT_RUNTIME_PROOF']
        elif path in compatibility:
            category, reasons = 'COMPATIBILITY_DECLARATION_ONLY', ['EXPLICIT_EXISTING_LAZY_EXPORT_TABLE; NOT_ACTIVE_LOADING_OR_RETIREMENT']
        elif path in tooling_reached:
            category, reasons = 'FORMAL_TOOLING_STATIC_DEPENDENCY', ['EXISTING_CLI_NON_PRODUCT_TOOLING_CATALOG_STATIC_REACHABILITY; NOT_PRODUCT_AUTHORITY_OR_RETIREMENT']
        elif record['role']=='product_source' and any(d.get('kind')=='constant_declaration' and d.get('name','').endswith(('_SCHEMA','_CONTRACT')) for d in record['declarations']) and all(any(d['kind']=='function' and d['name'].startswith(prefix) for d in record['definitions']) for prefix in ('run_', 'validate_', 'render_', 'write_')):
            category, reasons = 'REPORT_VALIDATION_CARRIER', ['SCHEMA_CONTRACT_PLUS_RUN_VALIDATE_RENDER_WRITE_DECLARATIONS; ACTUAL_RUNTIME_USE_UNKNOWN']
        elif path.startswith(('dev_harness/', 'tools/', 'scripts/')):
            category, reasons = 'DEVELOPMENT_SUPPORT', ['TOOL_DIRECTORY; CURRENT_PRODUCT_USE_NOT_INFERRED']
        elif record['role'] != 'product_source':
            category, reasons = 'SUPPORT_OR_DECLARATION', ['NON_PRODUCT_SOURCE_ROOT']
        else:
            category, reasons = 'UNKNOWN', ['NO_OWNER_OR_REACHABLE_IMPORT_PROOF; NOT_RETIRED']
        for rule in rules:
            if fnmatchcase(path, rule['path']) and any(d['qualified_name'] == rule.get('symbol') for d in record['definitions']):
                # A compatibility designation requires a real incoming import;
                # a suggestive filename alone can never establish this class.
                if rule['category'] == 'REFERENCED_COMPATIBILITY' and not incoming[path]:
                    continue
                category = rule['category']; reasons.append(rule['reason']); break
        role_candidates = [kind for kind, suffixes in {
            'OWNER_OR_SERVICE': ('Service', 'Store', 'Repository', 'Authority'),
            'EDITOR_OR_CONTROLLER': ('Window', 'Dialog', 'Controller', 'Widget'),
            'ADAPTER': ('Adapter', 'Provider'),
        }.items() if any(d['kind'] == 'class' and d['name'].endswith(suffixes) for d in record['definitions'])]
        row = {'category': category, 'reasons': reasons, 'features': sorted(members[path]),
               'static_incoming_count': len(incoming[path]), 'reachable_via': via.get(path),
               'role_candidates': role_candidates, 'role_proof': 'DECLARATION_SHAPE_ONLY_NOT_RUNTIME_ROLE',
               'retired': False, 'runtime_use': 'UNKNOWN_UNLESS_SEPARATE_RECEIPT'}
        classifications[path] = row
        record['maintenance_classification'] = row
    graph['file_classifications'] = classifications
    graph['symbol_features'] = {key: sorted(value) for key, value in sorted(symbols.items())}
    graph['file_anchor_features'] = {key: sorted(value) for key,value in sorted(file_anchors.items())}
    graph['file_tests'] = {path: sorted({test for f in members[path] for test in by_id[f]['test_files']})
                           for path in sorted(members)}
    graph['coverage']['maintenance'] = {
        'classification_counts': dict(sorted(Counter(r['category'] for r in classifications.values()).items())),
        'product_classification_counts': dict(sorted(Counter(classifications[r['path']]['category'] for r in index['files'] if r['role'] == 'product_source').items())),
        'unresolved_product_files': sorted(r['path'] for r in index['files'] if r['role'] == 'product_source' and classifications[r['path']]['category'] == 'UNKNOWN'),
        'max_feature_depth': max((f['depth'] for f in graph['features']), default=0),
        'parent_nodes': sum(bool(f['children']) for f in graph['features']),
        'leaf_nodes': sum(not f['children'] for f in graph['features']),
        'leaves_missing_contracts': [f['id'] for f in graph['features'] if not f['children'] and not f['contract']],
        'qualified_feature_states_are_not_inherited_from_parent': True,
    }
    unknown = Counter()
    for feature in graph['features']:
        review = feature['chain_review']
        if review['classification'] != 'UNKNOWN':
            continue
        if feature['children'] and not review.get('steps'):
            unknown['GROUP_NAVIGATION_NODE_NOT_EXECUTION_CLAIM'] += 1
        elif not review.get('steps'):
            unknown['EXACT_ENTRY_KNOWN_CROSS_LAYER_CHAIN_NOT_REVIEWED'] += 1
        elif review['declared_classification'] == 'UNKNOWN':
            unknown['EXPLICIT_REVIEW_LIMIT_OR_UNPROVEN_TERMINAL'] += 1
        else:
            for step in review['steps']:
                if step['source_check'] != 'PINNED_STATEMENT_MATCHED':
                    unknown[step['source_check']] += 1
    graph['coverage']['maintenance']['unknown_chain_reasons'] = dict(sorted(unknown.items()))


def query_impact(graph, path, symbol=None, *, limit=40):
    """Direct file/symbol membership versus reverse potential impact are separate."""
    path = path.replace('\\', '/').removeprefix('file:')
    direct = set(graph.get('file_features', {}).get(path, []))
    owner_scope = set()
    if symbol:
        names = [r[0] for r in graph.get('symbol_navigation', {}).get(path, []) if r[0] == symbol]
        if len(names) != 1:
            return {'status': 'AMBIGUOUS_OR_MISSING_SYMBOL', 'path': path, 'symbol': symbol}
        direct = set(graph.get('symbol_features', {}).get(path+'::'+symbol, []))
        for key, features in graph.get('symbol_features', {}).items():
            if key.startswith(path+'::') and symbol.startswith(key.split('::', 1)[1]+'.'):
                owner_scope.update(features)
    reverse = defaultdict(set)
    for edge in graph['edges']:
        if edge['kind'] == 'static_import': reverse[edge['to'][5:]].add(edge['from'][5:])
    for edge in graph.get('call_navigation', []): reverse[edge['to']].add(edge['from'])
    seen, pending, via = {path}, deque([path]), {}
    while pending:
        current = pending.popleft()
        for target in sorted(reverse[current]):
            if target not in seen:
                seen.add(target); pending.append(target); via[target] = current
    anchor_features = set(graph.get('file_anchor_features',{}).get(path, [])) if not symbol else set()
    indirect = {fid for name in seen-{path} for fid in [*graph['file_features'].get(name, []), *graph.get('file_anchor_features',{}).get(name, [])]}
    # Product dependencies are a separate, annotated possibility (including
    # conditional branches), never proof of a runtime failure.
    changed, annotated = set(direct | indirect | owner_scope | anchor_features), set()
    while True:
        new = {e['from'] for e in graph['edges'] if e['kind'] == 'product_dependency_declared' and e['to'] in changed} - changed
        if not new: break
        changed.update(new); annotated.update(new)
    related = direct | indirect | annotated | owner_scope | anchor_features
    tests = {test for f in graph['features'] if f['id'] in related for test in f['test_files']}
    return {'status': 'STATIC_POTENTIAL_IMPACT_NOT_RUNTIME_FAILURE', 'path': path, 'symbol': symbol,
            'direct_features': sorted(direct), 'file_scope_potential_features': graph['file_features'].get(path, []),
            'owner_scope_potential_features': sorted(owner_scope-direct),
            'explicit_source_anchor_features': sorted(anchor_features-direct),
            'indirect_code_features': sorted(indirect-direct), 'annotated_potential_features': sorted(annotated-direct),
            'affected_files_total': len(seen), 'affected_files': sorted(seen)[:limit],
            'reverse_via': {k: via[k] for k in sorted(via)[:limit]}, 'test_files_total': len(tests), 'test_files': sorted(tests)[:limit],
            'user_flows': [{'id': f['id'], 'entry': f.get('operation_entry', 'UNKNOWN')} for f in graph['features'] if f['id'] in related][:limit],
            'direct_call_navigation': [row for row in graph.get('call_navigation', []) if path in {row['from'],row['to']}][:limit],
            'dynamic_syntax_not_dispatch': graph.get('dynamic_navigation', {}).get(path, [])[:limit],
            'unresolved_call_reasons': graph.get('unresolved_calls_by_file', {}).get(path, {}),
            'annotated_dependency_edges': [{key: row.get(key) for key in ('from','to','dependency_scope','condition','proof')} for row in graph['edges']
                if row['kind']=='product_dependency_declared' and row['from'] in related][:limit],
            'truncated': len(seen)>limit or len(tests)>limit}


def query_map(graph, *, feature=None, path=None, symbol=None, issue=None, category=None, limit=40):
    if feature:
        found = [f for f in graph['features'] if f['id'] == feature]
        return {'status': 'FOUND' if found else 'NOT_FOUND', 'feature': found[0] if found else None}
    if path:
        return query_impact(graph, path, symbol, limit=limit)
    if issue:
        features = [f for f in graph['features'] if any(r['id'] == issue for r in [*f['authority_status'], *f['field_issues']])]
        dependencies = Counter(e['to'] for e in graph['edges'] if e['kind'] == 'product_dependency_declared' and e['from'] in {f['id'] for f in features})
        return {'status': 'LEDGER_AND_FIELD_REFERENCE_ONLY', 'issue': issue,
                'features': [{'id': f['id'], 'authority_status': f['authority_status'], 'owners': f['owners']} for f in features],
                'shared_dependencies': [{'id': k, 'linked_features': n,
                    'owners': next((f['owners'] for f in graph['features'] if f['id']==k), [])} for k, n in sorted(dependencies.items()) if n>1],
                'reviewed_shared_dependencies': [r for r in graph.get('shared_technical_dependencies', []) if any(a['id']==issue for a in r['authority_status'])]}
    if category:
        rows = [{'path': p, **r} for p, r in graph.get('file_classifications', {}).items() if r['category']==category]
        return {'category': category, 'total': len(rows), 'files': rows[:limit], 'truncated': len(rows)>limit}
    return {'features': [{'id': f['id'], 'parent_id': f['parent_id'], 'title': f['title']} for f in graph['features']],
            'maintenance': graph['coverage'].get('maintenance', {})}
