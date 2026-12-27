"""Map semantics only: fixtures never import product modules or run a service."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import shutil

import pytest
from typer.testing import CliRunner

from dev_harness.capability_map import build_capability_map, compare_maps, write_capability_map, LEDGER, FIELD_ISSUES
from dev_harness.capability_map_semantics import AnchorSource, encode_source_index, decoded_definitions, decoded_call_references, pin_static_targets
from dev_harness.capability_map_maintenance import query_map
from dev_harness.capability_map_view import render_html
from tests_dev_harness.test_capability_map import put, source_tree


def pin(root, path, symbol, statement):
    raw=(root/path).read_bytes(); model=AnchorSource(raw.decode())
    line=next(i for i,s in enumerate(model.lines,1) if s.strip()==statement)
    return {'path':path,'symbol':symbol,'line':line,'statement':statement,'source_sha256':sha256(raw).hexdigest(),
            'kind':'DIRECT_CALL','semantic_anchor':model.pin(symbol,line)}


def reviewed(root, annotations):
    annotations['features'][1]['chain_review']={'classification':'SOURCE_CONNECTED', 'steps':[
        pin(root,'automation_studio/surface.py','open_view','return Owner()')]}
    index,_=build_capability_map(root,annotations={'features':[]})
    step=annotations['features'][1]['chain_review']['steps'][0]
    step['static_targets']=pin_static_targets(root,step,{r['path']:r for r in index['files']},{})


def test_unrelated_function_preserves_exact_scope_pin_and_updates_line(source_tree):
    root,a=source_tree;reviewed(root,a)
    _,before=build_capability_map(root,annotations=a)
    path=root/'automation_studio/surface.py';path.write_text('def unrelated():\n    return 42\n'+path.read_text())
    _,after=build_capability_map(root,annotations=a)
    feature=next(f for f in after['features'] if f['id']=='product.view')
    step=feature['chain_review']['steps'][0]
    assert feature['chain_review']['classification']=='SOURCE_CONNECTED'
    assert step['file_check']=='FILE_CHANGED' and step['line']==6
    delta=compare_maps(before,after)
    assert 'automation_studio/surface.py::unrelated' in delta['changed_symbols']
    assert not delta['invalidated_chain_anchors']


@pytest.mark.parametrize('replacement,reason',[
    ('from .base import Owner\ndef open_view():\n    x=1\n    return Owner()\n','SYMBOL_SEMANTICS_CHANGED'),
    ('from .different import Owner\nimport missing_external\ndef open_view():\n    return Owner()\n','NAME_BINDING_OR_TARGET_CHANGED'),
    ('from .base import Owner\ndef open_view():\n    return Owner()\ndef open_view():\n    return Owner()\n','AMBIGUOUS_OR_MISSING_SYMBOL'),
    ('def renamed():\n    return None\n','AMBIGUOUS_OR_MISSING_SYMBOL'),
])
def test_changed_contract_target_or_ambiguous_identity_invalidates(source_tree,replacement,reason):
    root,a=source_tree;reviewed(root,a)
    put(root,'automation_studio/surface.py',replacement)
    _,g=build_capability_map(root,annotations=a)
    f=next(f for f in g['features'] if f['id']=='product.view')
    assert f['chain_review']['classification']=='UNKNOWN'
    assert f['chain_review']['steps'][0]['source_check']==reason


def test_unpinned_legacy_statement_cannot_be_restored_by_matching_text(source_tree):
    root,a=source_tree;reviewed(root,a)
    del a['features'][1]['chain_review']['steps'][0]['semantic_anchor']
    path=root/'automation_studio/surface.py';path.write_text(path.read_text()+'\ndef other(): pass\n')
    _,g=build_capability_map(root,annotations=a)
    assert next(f for f in g['features'] if f['id']=='product.view')['chain_review']['classification']=='UNKNOWN'


@pytest.mark.parametrize('change,expected',[('unrelated','SOURCE_CONNECTED'),('target_body','UNKNOWN')])
def test_imported_target_semantics_are_checked_without_whole_file_invalidation(source_tree,change,expected):
    root,a=source_tree;reviewed(root,a)
    path=root/'automation_studio/base.py';source=path.read_text()
    path.write_text(source+'\ndef unrelated(): return 7\n' if change=='unrelated' else source.replace('return VALUE','return VALUE+1'))
    _,g=build_capability_map(root,annotations=a)
    f=next(f for f in g['features'] if f['id']=='product.view')
    assert f['chain_review']['classification']==expected
    if change=='target_body':assert f['chain_review']['steps'][0]['source_check']=='STATIC_TARGET_SEMANTICS_OR_BINDING_CHANGED'


def test_new_global_with_parameter_spelling_does_not_change_function_context():
    before=AnchorSource('def f(value):\n    return value\n')
    pin=before.pin('f',2)
    after=AnchorSource('def value(): return 9\ndef f(value):\n    return value\n')
    assert after.check(pin)[0]=='PINNED_STATEMENT_MATCHED'


def test_conditional_import_guard_change_invalidates_even_unchanged_function(source_tree):
    root,a=source_tree
    source='if True:\n    from .base import Owner\ndef open_view():\n    return Owner()\n'
    put(root,'automation_studio/surface.py',source);reviewed(root,a)
    put(root,'automation_studio/surface.py',source.replace('if True:', 'if False:'))
    i,g=build_capability_map(root,annotations=a)
    f=next(f for f in g['features'] if f['id']=='product.view')
    assert f['chain_review']['classification']=='UNKNOWN'
    assert f['chain_review']['steps'][0]['source_check']=='NAME_BINDING_OR_TARGET_CHANGED'
    record=next(r for r in i['files'] if r['path']=='automation_studio/surface.py')
    assert record['call_references'][0][3] is None


@pytest.mark.parametrize('chain',[('Editor','Compiler','Runner'),('Resource','Snapshot','TrainingRunner')])
def test_two_independent_product_chains_use_same_generic_index_and_queries(tmp_path,chain):
    root=tmp_path;left,middle,right=chain
    put(root,'automation_studio/end.py',f'def {right}():\n    return None\n')
    put(root,'automation_studio/middle.py',f'from .end import {right}\ndef {middle}():\n    return {right}()\n')
    put(root,'automation_studio/ui.py',f'from .middle import {middle}\ndef {left}():\n    return {middle}()\n')
    put(root,LEDGER,'| P0-04a | OPEN | Owner | only integration missing |\n')
    a={'features':[{'id':'group','title':'Group','domain':'Test','sources':[], 'entries':[], 'p0':['P0-04a']},
        {'id':'flow','parent_id':'group','title':'Flow','domain':'Test','sources':['automation_studio/ui.py'],
         'entries':[{'path':'automation_studio/ui.py','symbol':left}],
         'owners':[{'path':'automation_studio/middle.py','symbol':middle}],
         'contract':{'inputs':'saved source','outputs':'formal result'},'p0':['P0-04a'],
         'chain_review':{'classification':'SOURCE_CONNECTED','steps':[pin(root,'automation_studio/ui.py',left,f'return {middle}()'),pin(root,'automation_studio/middle.py',middle,f'return {right}()')]}}]}
    i,g=build_capability_map(root,annotations=a)
    assert len(g['call_navigation'])==2
    assert all(r['proof']=='STATIC_POTENTIAL_REFERENCE_NOT_OBSERVED_DISPATCH' for r in g['call_navigation'])
    impact=query_map(g,path='automation_studio/end.py')
    assert 'flow' in impact['indirect_code_features']
    f=query_map(g,feature='flow')['feature']
    assert f['depth']==2 and f['states']['real_machine']=='UNKNOWN'
    assert f['authority_status'][0]['raw_status']=='OPEN'
    assert query_map(g,issue='P0-04a')['features']
    assert query_map(g,path='automation_studio/ui.py',symbol=left)['direct_features']==['flow']
    before=deepcopy(g);put(root,'automation_studio/end.py',f'def {right}():\n    return 5\n')
    _,after=build_capability_map(root,annotations=a)
    assert 'flow' in compare_maps(before,after)['affected_features']


def test_dynamic_dispatch_alias_shadow_and_duplicate_module_stay_unknown(source_tree):
    root,a=source_tree
    put(root,'automation_studio/calls.py','from .base import Owner as X\ndef example(X, handler):\n    X()\n    handler.invoke()\n')
    i,g=build_capability_map(root,annotations=a)
    r=next(r for r in i['files'] if r['path'].endswith('calls.py'))
    assert all(row[3] is None for row in r['call_references'])
    put(root,'automation_studio/base.pyi','class Owner: ...\n')
    i,g=build_capability_map(root,annotations=a)
    assert any(r['reason']=='AMBIGUOUS_MODULE_IDENTITY' for r in i['unresolved_imports'])


def test_same_line_multiple_imports_resolve_exact_modules_and_qt_remains_syntax(source_tree):
    root,a=source_tree
    put(root,'automation_studio/other.py','def action(): return None\n')
    put(root,'automation_studio/calls.py','import automation_studio.base as a, automation_studio.other as b\ndef f():\n    a.Owner()\n    b.action()\n    button.clicked.connect(handler)\n')
    i,g=build_capability_map(root,annotations=a)
    r=next(r for r in i['files'] if r['path'].endswith('calls.py'))
    assert [row[3] for row in r['call_references'][:2]]==['automation_studio/base.py','automation_studio/other.py']
    assert r['special_calls'][0]['kind']=='POSSIBLE_QT_SIGNAL_SLOT_SYNTAX'
    assert 'UNPROVEN' in r['special_calls'][0]['proof']


def test_lambda_loop_shadow_and_wildcard_are_not_promoted_to_direct_calls(source_tree):
    root,a=source_tree
    put(root,'automation_studio/calls.py','from .base import Owner\ndef f():\n    callback=lambda Owner: Owner()\n    for Owner in values:\n        Owner()\n')
    i,_=build_capability_map(root,annotations=a)
    r=next(r for r in i['files'] if r['path'].endswith('calls.py'))
    assert all(row[3] is None for row in r['call_references'])
    put(root,'automation_studio/calls.py','from unknown import *\ndef local(): pass\ndef caller(): local()\n')
    i,_=build_capability_map(root,annotations=a)
    r=next(r for r in i['files'] if r['path'].endswith('calls.py'))
    assert r['call_references'][0][5]=='WILDCARD_IMPORT_MAY_SHADOW_BINDING'


def test_historical_filename_does_not_infer_retirement_or_current_owner(source_tree):
    root,a=source_tree
    put(root,'automation_studio/v4300_candidate_hotfix.py','def helper(): return 1\n')
    _,g=build_capability_map(root,annotations=a)
    role=g['file_classifications']['automation_studio/v4300_candidate_hotfix.py']
    assert role['category']=='UNKNOWN' and not role['retired']
    put(root,'automation_studio/base.py','from .v4300_candidate_hotfix import helper\nclass Owner: pass\n')
    _,g=build_capability_map(root,annotations=a)
    assert g['file_classifications']['automation_studio/v4300_candidate_hotfix.py']['category']=='PRODUCT_STATIC_DEPENDENCY'


def test_readonly_report_contract_and_lazy_compatibility_are_not_owners(source_tree):
    root,a=source_tree
    put(root,'automation_studio/report.py',"REPORT_SCHEMA='safe.report.v1'\ndef run_report(): pass\ndef validate_report(): pass\ndef render_report(): pass\ndef write_report(): pass\n")
    put(root,'automation_studio/runtime_plan/compat_exports.py',"LAZY_COMPAT_EXPORTS={'old':('automation_studio.old','old')}\n")
    put(root,'automation_studio/old.py','def old(): pass\n')
    _,g=build_capability_map(root,annotations=a)
    assert g['file_classifications']['automation_studio/report.py']['category']=='REPORT_VALIDATION_CARRIER'
    assert g['file_classifications']['automation_studio/old.py']['category']=='COMPATIBILITY_DECLARATION_ONLY'
    assert not any(r['retired'] for r in g['file_classifications'].values())


def test_layer_status_is_read_from_current_ledger_not_parent_or_test_presence(source_tree):
    root,a=source_tree
    child=deepcopy(a['features'][1]);child.update(id='leaf',parent_id='product.view',evidence=[])
    a['features'].append(child)
    _,g=build_capability_map(root,annotations=a)
    assert next(f for f in g['features'] if f['id']=='leaf')['states']['real_machine']=='UNKNOWN'
    put(root,LEDGER,'| P0-02a | BLOCKED | Owner | final identity proof |\n')
    _,g=build_capability_map(root,annotations=a)
    assert all(f['authority_status'][0]['raw_status']=='BLOCKED' for f in g['features'])
    a['features'][0]['parent_id']='leaf'
    a['features'][1]['parent_id']='product.base'
    with pytest.raises(ValueError,match='FEATURE_PARENT_CYCLE'):build_capability_map(root,annotations=a)


@pytest.mark.parametrize('scope,expected',[('open_view','SOURCE_CONNECTED'),('Owner','UNKNOWN')])
def test_leaf_can_reference_one_review_only_for_exact_covered_operation(source_tree,scope,expected):
    root,a=source_tree;reviewed(root,a)
    child=deepcopy(a['features'][1]);child.update(id='leaf',parent_id='product.view',evidence=[],chain_review={
        'reuse_review':'product.view','scope_path':'automation_studio/surface.py','scope_symbol':scope})
    a['features'].append(child)
    _,g=build_capability_map(root,annotations=a)
    feature=next(f for f in g['features'] if f['id']=='leaf')
    assert feature['chain_review']['classification']==expected
    assert feature['states']['real_machine']=='UNKNOWN'


def test_cli_light_query_and_viewer_pure_js_navigation(source_tree,tmp_path):
    root,a=source_tree;output=root/'docs/generated/product_capability_map'
    write_capability_map(root,output,annotations=a)
    from dev_harness.cli import app
    result=CliRunner().invoke(app,['capability-query','--graph',str(output/'capability_graph.json'),'--file','automation_studio/base.py','--limit','2'])
    assert result.exit_code==0,result.output
    assert json.loads(result.output)['truncated']
    html=(output/'index.html').read_text(encoding='utf-8')
    assert 'maintenanceResult' in html and 'parent_id' in html and 'fetch(' not in html
    node=shutil.which('node')
    if node:
        data=html.split('<script type="application/json" id="map-data">')[1].split('</script>',1)[0]
        start=html.index('function maintenanceResult(');end=html.index('function maintenanceQuery(',start)
        script='const D='+data+';\n'+html[start:end]+"\nconsole.log(JSON.stringify(maintenanceResult('file','automation_studio/base.py','')));"
        js=tmp_path/'offline-query.js';js.write_text(script,encoding='utf-8')
        actual=json.loads(subprocess.check_output([node,str(js)],text=True,encoding='utf-8'))
        assert actual['direct_features']==['product.base']
        assert actual['explicit_source_anchor_features']==['product.view']
        assert 'product.view' in actual['indirect_code_features']
    again={p.name:p.read_bytes() for p in output.iterdir()}
    write_capability_map(root,output,annotations=a)
    assert again=={p.name:p.read_bytes() for p in output.iterdir()}


def test_exact_call_query_refuses_mixed_source_snapshots(source_tree):
    root,a=source_tree;output=root/'docs/generated/product_capability_map'
    write_capability_map(root,output,annotations=a)
    from dev_harness.cli import app
    args=['capability-query','--graph',str(output/'capability_graph.json'),'--file','automation_studio/surface.py','--symbol','open_view','--calls','--limit','1']
    result=CliRunner().invoke(app,args)
    assert result.exit_code==0,result.output
    data=json.loads(result.output)
    assert len(data['exact_call_references'])==1
    assert data['exact_call_references'][0][3]=='automation_studio/base.py'
    constant=CliRunner().invoke(app,['capability-query','--graph',str(output/'capability_graph.json'),'--file','automation_studio/base.py','--symbol','VALUE'])
    assert constant.exit_code==0,constant.output
    assert json.loads(constant.output)['resolved_symbol']['qualified_name']=='VALUE'
    index=json.loads((output/'source_index.json').read_text(encoding='utf-8'))
    index['provenance']['input_fingerprint']='different_snapshot'
    (output/'source_index.json').write_text(json.dumps(index),encoding='utf-8')
    result=CliRunner().invoke(app,args)
    assert result.exit_code!=0 and 'SOURCE_INDEX_SNAPSHOT_MISMATCH' in result.output


def test_columnar_source_index_retains_all_symbol_ids_and_call_evidence(source_tree):
    root,a=source_tree
    put(root,'automation_studio/many.py','from .base import Owner\ndef repeated():\n'+('    Owner()\n'*200))
    index,_=build_capability_map(root,annotations=a)
    packed=encode_source_index(index)
    assert len(json.dumps(packed)) < len(json.dumps(index))
    for original,encoded in zip(index['files'],packed['files']):
        definitions=decoded_definitions(packed,encoded)
        assert definitions==original['definitions']
        assert [definitions[n]['id'] for n in encoded['symbols']]==original['symbols']
        assert decoded_call_references(packed,encoded)==original['call_references']
